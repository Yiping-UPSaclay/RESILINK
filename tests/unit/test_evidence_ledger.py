"""Accepted evidence in git and priors fitted from it (roadmap DEP1): the ledger's rules, the interval-mixture fit
(A-EVD-01), the consistency check of rules against their evidence, and the export from the Review queue."""

from __future__ import annotations

import math

import pytest
import yaml

from resilink.domain.vocab import Tier
from resilink.knowledge.evidence import (
    LedgerEvidence,
    LedgerFile,
    check,
    export_accepted,
    fit_prior,
    load_ledger,
    write_ledger_file,
)
from resilink.knowledge.store import KnowledgeStore
from resilink.ops import SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context

load_builtin_ops()
Q = "telecom.mobile_site.backup_h"
PAGE = ("Les antennes relais disposent d'une autonomie (batterie locale) de 3 heures. L'opérateur affirme pouvoir "
        "faire fonctionner ses antennes jusqu'à 20 min après une coupure. Ailleurs, de 1 à 2 heures selon les sites.")


def _ev(eid: str, **kw) -> LedgerEvidence:
    base = {"unit": "h", "doc_id": "doc", "page": 1, "quote": "a verbatim quote", "reviewer": "human:test",
            "reviewed_on": "2026-12-03"}
    return LedgerEvidence(evidence_id=eid, **{**base, **kw})


def _ledger(*items: LedgerEvidence) -> dict[str, LedgerFile]:
    return {Q: LedgerFile(quantity=Q, unit="h", evidence=list(items))}


POINT = _ev("ev-000000000a", value=3.0)
UP_TO = _ev("ev-000000000b", high=20.0, unit="min")
RANGE = _ev("ev-000000000c", low=1.0, high=2.0)


def test_fit_mixes_stated_ranges_with_their_weights():
    fit = fit_prior(Q, {POINT.evidence_id: 1.0, UP_TO.evidence_id: 2.0, RANGE.evidence_id: 1.0},
                    _ledger(POINT, UP_TO, RANGE))
    # components: point 3 h; "up to 20 min" = uniform [0, 1/3] h; uniform [1, 2] h
    means, variances, w = [3.0, 1 / 6, 1.5], [0.0, (1 / 3) ** 2 / 12, 1 / 12], [1.0, 2.0, 1.0]
    mean = sum(a * b for a, b in zip(w, means, strict=True)) / 4
    second = sum(a * (v + m * m) for a, v, m in zip(w, variances, means, strict=True)) / 4
    assert fit.mean == pytest.approx(mean) and fit.sd == pytest.approx(math.sqrt(second - mean**2))
    assert [(c.low, c.high) for c in fit.components] == [(3.0, 3.0), (0.0, pytest.approx(1 / 3)), (1.0, 2.0)]
    assert fit.spec() == {"family": "gamma", "mean": round(mean, 3), "cv": round(fit.sd / mean, 3)}
    assert fit_prior(Q, None, _ledger(POINT, RANGE)).mean == pytest.approx(2.25)  # all items, weight 1


def test_fit_refuses_lower_bounds_and_unknown_items_and_fixes_a_single_point():
    low_only = _ev("ev-000000000d", low=4.0)
    with pytest.raises(ValueError, match="only a lower bound"):
        fit_prior(Q, None, _ledger(POINT, low_only))
    with pytest.raises(ValueError, match="not accepted evidence"):
        fit_prior(Q, {"ev-ffffffffff": 1.0}, _ledger(POINT))
    with pytest.raises(ValueError, match="positive"):
        fit_prior(Q, {POINT.evidence_id: 0.0}, _ledger(POINT))
    with pytest.raises(ValueError, match="no accepted evidence"):
        fit_prior("telecom.exchange.backup_h", None, _ledger(POINT))
    assert fit_prior(Q, None, _ledger(POINT)).spec() == {"family": "fixed", "value": 3.0}
    with pytest.raises(ValueError, match="cannot be converted"):
        _ev("ev-000000000e", value=1.0, unit="kg").interval("h")


def test_ledger_files_follow_the_ontology(tmp_path):
    write_ledger_file(LedgerFile(quantity=Q, unit="h", evidence=[POINT, UP_TO]), tmp_path)
    assert [e.evidence_id for e in load_ledger(tmp_path)[Q].evidence] == [POINT.evidence_id, UP_TO.evidence_id]
    d = tmp_path / "knowledge" / "evidence" / "accepted"
    (d / "telecom.exchange.backup_h.yaml").write_text(yaml.safe_dump(
        {"quantity": "telecom.exchange.backup_h", "unit": "h", "evidence": [POINT.model_dump()]}), encoding="utf-8")
    with pytest.raises(ValueError, match="in both"):
        load_ledger(tmp_path)
    (d / "telecom.exchange.backup_h.yaml").write_text(yaml.safe_dump(
        {"quantity": "telecom.exchange.backup_h", "unit": "min", "evidence": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="the ontology says"):
        load_ledger(tmp_path)
    (d / "telecom.exchange.backup_h.yaml").unlink()
    (d / "other.yaml").write_text(yaml.safe_dump({"quantity": Q, "unit": "h", "evidence": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="name it"):
        load_ledger(tmp_path)


def _rule(**kw) -> dict:
    return {"id": "R-T", "dependent": "telecom.mobile_site", "supporter": "elec.sub_mv_lv", "mechanism": "power_supply",
            "status": "evidence_backed", "evidence_ids": [POINT.evidence_id, RANGE.evidence_id], **kw}


def test_check_recomputes_each_fitted_backup_from_its_evidence():
    ledger = _ledger(POINT, RANGE)
    fit = {"quantity": Q, "method": "interval_mixture@1", "weights": {POINT.evidence_id: 1, RANGE.evidence_id: 1}}
    spec = fit_prior(Q, None, ledger).spec()
    good = check({"rules": [_rule(backup_h={**spec, "fit": fit})]}, ledger, assumptions=[])
    assert good.ok and good.fits == {"R-T": spec}
    stale = check({"rules": [_rule(backup_h={"family": "gamma", "mean": 2.0, "cv": 0.5, "fit": fit})]}, ledger, assumptions=[])
    assert not stale.ok and "its evidence and weights give" in stale.problems[0]
    missing = check({"rules": [_rule(evidence_ids=["ev-ffffffffff"], backup_h={"family": "fixed", "value": 1.0})]},
                    ledger, assumptions=[])
    assert any("not in knowledge/evidence/accepted" in p for p in missing.problems)
    bare = check({"rules": [_rule(evidence_ids=[], backup_h={"family": "fixed", "value": 1.0})]}, ledger, assumptions=[])
    assert bare.problems == ["R-T is evidence_backed but cites no evidence"]
    placeholder = check({"rules": [_rule(status="placeholder", backup_h={**spec, "fit": fit})]}, ledger, assumptions=[])
    assert placeholder.problems == ["R-T has a fitted backup but is still placeholder"]
    uncited = check({"rules": [_rule(evidence_ids=[POINT.evidence_id], backup_h={**spec, "fit": fit})]}, ledger, assumptions=[])
    assert any("does not cite" in p for p in uncited.problems)


def test_the_repository_knowledge_is_consistent():
    """Every rule, assumption and fitted backup in git agrees with the accepted evidence in git."""
    from resilink.dependencies.model import load_rules
    from resilink.io.paths import resolve

    rules = load_rules(resolve("knowledge/dependency_rules.yaml"))  # the schema the model loads
    rep = check()
    assert rep.ok, rep.problems
    backed = [r.id for r in rules.rules if r.status == "evidence_backed"]
    assert backed and set(backed) <= {r.id for r in rules.rules if r.evidence_ids}


def test_accepted_evidence_is_exported_to_git_once(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.duckdb")
    store.replace_document({"doc_id": "doc", "title": "Doc", "url": "https://docs.example/doc.pdf", "licence": "test",
                            "tier": "public", "sha256": "0" * 64, "pages": 1, "kind": "external"},
                           [(1, "p. 1", PAGE)], [("doc:p1:c0", 1, PAGE)])
    agent = make_context("agent:curator", tier=Tier.PUBLIC, autonomy=SideEffect.PROPOSE, data=tmp_path, record=False)
    human = make_context("human:test", tier=Tier.INTERNAL, autonomy=SideEffect.ADMIN, data=tmp_path, record=False)
    agent.extras["knowledge"] = human.extras["knowledge"] = store
    base = {"quantity": Q, "doc_id": "doc", "page": 1}
    with pytest.raises(ValueError, match="cannot be converted"):
        call("evidence.propose", {**base, "high": 20, "unit": "kg", "quote": "jusqu'à 20 min après une coupure"}, agent)
    up_to = call("evidence.propose", {**base, "high": 20, "unit": "min", "conditions": "one operator",
                                      "quote": "jusqu'à 20 min après une coupure"}, agent).output
    point = call("evidence.propose", {**base, "value": 3, "unit": "h",
                                      "quote": "autonomie (batterie locale) de 3 heures"}, agent).output
    other = call("evidence.propose", {**base, "low": 1, "high": 2, "unit": "h",
                                      "quote": "de 1 à 2 heures selon les sites"}, agent).output
    call("proposals.decide", {"proposal_id": up_to.proposal_id, "approve": True, "note": "recent, one operator"}, human)
    call("proposals.decide", {"proposal_id": point.proposal_id, "approve": True}, human)
    call("proposals.decide", {"proposal_id": other.proposal_id, "approve": False}, human)

    root = tmp_path / "repo"
    rep = export_accepted(store, root)
    assert sorted(rep.added) == sorted([up_to.evidence_id, point.evidence_id]) and not rep.conflicts
    assert rep.files == [f"knowledge/evidence/accepted/{Q}.yaml"]
    led = load_ledger(root)[Q].evidence
    first = next(e for e in led if e.evidence_id == up_to.evidence_id)
    assert (first.high, first.unit, first.proposed_by, first.reviewer, first.note) == (
        20.0, "min", "agent:curator", "human:test", "recent, one operator")
    assert first.interval("h") == (0.0, pytest.approx(1 / 3))
    again = export_accepted(store, root)
    assert not again.added and sorted(again.already) == sorted(rep.added)
    assert fit_prior(Q, None, load_ledger(root)).spec()["family"] == "gamma"
    rep = check({"rules": []}, load_ledger(root), store=store, assumptions=[])
    assert rep.ok and rep.quotes_checked == 2


def test_shares_above_a_threshold_cross_check_a_prior_without_failing_it():
    from scipy import stats

    from resilink.knowledge.evidence import cross_checks, share_at_least

    spec = {"family": "gamma", "mean": 0.875, "cv": 1.405}
    shape = 1 / 1.405**2
    assert share_at_least(spec, 1.0) == pytest.approx(stats.gamma.sf(1.0, shape, scale=0.875 / shape))
    assert share_at_least({"family": "fixed", "value": 3.0}, 1.0) == 1.0
    assert share_at_least({"family": "fixed", "value": 0.5}, 1.0) == 0.0
    uk = LedgerEvidence(evidence_id="ev-00000000f1", value=20.0, unit="%", doc_id="ofcom", page=4,
                        quote="a verbatim quote", reviewer="human:test", reviewed_on="2026-12-03")
    ledger = {**_ledger(POINT), "telecom.mobile_site.share_backup_1h": LedgerFile(
        quantity="telecom.mobile_site.share_backup_1h", unit="share", evidence=[uk])}
    out = {c["quantity"]: c for c in cross_checks(Q, spec, ledger)}
    assert out["telecom.mobile_site.share_backup_1h"]["at_least"] == 1.0
    assert out["telecom.mobile_site.share_backup_1h"]["evidence"][0]["value"] == 0.2  # 20 % as a share
    assert out["telecom.mobile_site.share_backup_6h"]["evidence"] == []
    assert out["telecom.mobile_site.share_backup_6h"]["prior"] < out["telecom.mobile_site.share_backup_1h"]["prior"]
