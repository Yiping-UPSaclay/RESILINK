"""Known links between assets (``known_links@1.0.0``, ADR-0012): reading files, placing them, drawing them."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from resilink.dependencies import KnownLinkSet, load_links, load_rules
from resilink.dependencies.links import KnownLinks
from resilink.io.paths import resolve
from resilink.registry import get_registry

SYN = "synthetic-2026.11.0"
S00, S10 = "telecom.mobile_site:syn:S00", "telecom.mobile_site:syn:S10"
COMPRESSOR = "gas.compressor:syn:C1"


@pytest.fixture(scope="module")
def rules():
    return load_rules(resolve("knowledge/dependency_rules.yaml"))


@pytest.fixture(scope="module")
def substations(net):
    return sorted(r for r in net.index if r.startswith("elec.sub_mv_lv:"))[:3]


def placed(net, links, rules=None):
    systems = get_registry().system_catalog().systems
    return KnownLinkSet(net, SYN, KnownLinks.model_validate({"links": links}), rules, systems)


def test_a_french_spreadsheet_reads_like_any_other(tmp_path):
    path = tmp_path / "links.csv"
    path.write_bytes("\ufeffdependent;supporter;p;backup_h\nsyn:S00;fp:x;0,25;1,5\nsyn:S10;none;;\n".encode())
    links = load_links(path).links
    assert (links[0].p, links[0].backup_h) == (0.25, 1.5)
    assert links[1].supporter == "none" and links[1].p == 1.0
    table = tmp_path / "links.parquet"
    pd.DataFrame({"dependent": ["a", "b"], "supporter": ["c", "d"], "p": [0.5, None]}).to_parquet(table)
    assert [x.p for x in load_links(table).links] == [0.5, 1.0]


@pytest.mark.parametrize(("text", "says"), [
    ("dependent,supporter,p\na,b,1.4\n", "line 2: p"),
    ("dependent,supporter\na,b\nc,\n", "line 3: supporter"),
    ("dependent,supporter,oops\na,b,c\n", "line 2: oops"),
    ("dependent,supporter\na,b,c\n", "line 2 has more values"),
    ("dependent,supporter\n", "no link in the file"),
])
def test_a_wrong_file_is_refused_with_the_line(tmp_path, text, says):
    path = tmp_path / "links.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=says):
        load_links(path)


def test_assets_may_be_named_without_their_class_but_must_exist(net, substations):
    one = placed(net, [{"dependent": "syn:S00", "supporter": substations[0]}])
    assert one.to_frame()[["dependent_rid", "supporter_rid", "basis"]].values.tolist() == [[S00, substations[0], "known"]]
    with pytest.raises(ValueError, match=r"not in this release.*syn:NOWHERE"):
        placed(net, [{"dependent": "syn:NOWHERE", "supporter": substations[0]}])


def test_a_known_link_replaces_the_rules_for_that_asset_and_no_other(net, rules, substations):
    by_rule = placed(net, [{"dependent": COMPRESSOR, "supporter": "none", "rule": "R-GAS-01"}], rules).to_frame()
    everything = placed(net, [{"dependent": S00, "supporter": substations[0]}], rules).to_frame()
    alone = KnownLinkSet(net, SYN, KnownLinks.model_validate({"releases": ["elsewhere-*"], "links": [
        {"dependent": "x", "supporter": "y"}]}), rules, get_registry().system_catalog().systems).to_frame()
    key = ["dependent_rid", "supporter_rid", "rule_id", "p"]
    # one rule answered: only its links go, the compressor still needs power for its auxiliaries
    kept = alone[~((alone.dependent_rid == COMPRESSOR) & (alone.rule_id == "R-GAS-01"))]
    assert by_rule[key].values.tolist() == kept[key].values.tolist() and len(kept) < len(alone)
    assert by_rule[by_rule.dependent_rid == COMPRESSOR].rule_id.tolist() == ["R-GAS-03"]
    # no rule named: the link settles what the asset relies on for that mechanism
    assert everything[everything.dependent_rid == S00][["supporter_rid", "p", "basis"]].values.tolist() == [[substations[0], 1.0, "known"]]
    others = everything[everything.dependent_rid != S00]
    assert others[key].values.tolist() == alone[alone.dependent_rid != S00][key].values.tolist()


def test_draws_follow_the_probabilities_and_alternatives_exclude_each_other(net, substations):
    a, b, c = substations
    known = placed(net, [{"dependent": S00, "supporter": a, "p": 0.6, "group": "feeder"},
                         {"dependent": S10, "supporter": c, "p": 0.3, "backup_h": 4, "backup_cv": 0.5},
                         {"dependent": S00, "supporter": b, "p": 0.2, "group": "feeder"}])
    rng = np.random.default_rng(3)
    draws = [known.realise(rng) for _ in range(6000)]
    of = {r: net.index[r] for r in (S00, S10, a, b, c)}
    hit = {(i, j): np.mean([((d.dep_i == of[i]) & (d.dep_j == of[j])).any() for d in draws]) for i, j in ((S00, a), (S00, b), (S10, c))}
    assert hit[S00, a] == pytest.approx(0.6, abs=0.03)
    assert hit[S00, b] == pytest.approx(0.2, abs=0.03)
    assert hit[S10, c] == pytest.approx(0.3, abs=0.03)
    assert max(int((d.dep_i == of[S00]).sum()) for d in draws) == 1
    hours = np.concatenate([d.backup_h[d.dep_i == of[S10]] for d in draws])
    assert hours.mean() == pytest.approx(4, rel=0.06) and hours.std() == pytest.approx(2, rel=0.1)
    again = placed(net, [{"dependent": S00, "supporter": a}]).realise(np.random.default_rng(0))
    assert (again.dep_i.tolist(), again.backup_h.tolist()) == ([of[S00]], [0.0])  # certain, and no backup stated


def test_a_link_without_a_backup_takes_that_of_the_rule(net, rules, substations):
    known = placed(net, [{"dependent": S00, "supporter": substations[0]}], rules)
    assert known.backup[0] == next(r.backup_h for r in rules.rules if r.id == "R-TEL-01")


def test_alternatives_cannot_add_up_to_more_than_one(net, substations):
    with pytest.raises(ValueError, match="more than 1"):
        placed(net, [{"dependent": S00, "supporter": x, "p": 0.7, "group": "g"} for x in substations[:2]])


def test_a_link_cannot_answer_a_rule_that_does_not_exist(net, rules):
    with pytest.raises(ValueError, match="R-XYZ-99"):
        placed(net, [{"dependent": S00, "supporter": "none", "rule": "R-XYZ-99"}], rules)
