import { Button, Callout, HTMLSelect, HTMLTable, Icon, NonIdealState, Spinner, Tag, Tooltip } from "@blueprintjs/core";
import { useState } from "react";
import { formatValue, SYSTEMS } from "./labels";
import { useAnswer, useStudy } from "./queries";
import { RAMP, range, rounded } from "./results";
import { ACTIONS, actionLabel, changeText, limitsText, planText, took, whereText, type AnswerRow, type Study } from "./studies";
import { useWorkspace } from "./store";

const count = (n: number | null | undefined) => (n ?? 0).toLocaleString("en-GB");
const ALL = "all";

/** A command to copy: the workspace reads, the terminal computes. */
export function Command({ children, about }: { children: string; about: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="command">
      <span>{about}</span>
      <code>{children}</code>
      <Button size="small" variant="minimal" icon={copied ? "tick" : "duplicate"} aria-label={`Copy: ${children}`} onClick={() => {
        void navigator.clipboard.writeText(children).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        });
      }} />
    </div>
  );
}

function Loss({ row, most }: { row: AnswerRow; most: number }) {
  const dark = useWorkspace((s) => s.dark);
  if (!row.loss) return <span className="quiet">{row.computed ? "–" : "Not computed yet"}</span>;
  return (
    <div className="loss">
      <i style={{ width: `${most ? Math.max((row.loss.value / most) * 100, 0.5) : 0}%`, background: RAMP[dark ? "dark" : "light"][2] }} />
      <b>{rounded(row.loss.value)}</b>
      <span className="quiet">{range(row.loss)}</span>
    </div>
  );
}

function Answers({ study, open, scenario, system }: { study: Study; open: string | null; scenario: string; system: string }) {
  const { select, showRun, showResults, setView } = useWorkspace();
  const most = Math.max(0, ...study.answers.map((a) => a.loss?.value ?? 0));
  const plans = study.answers.some((a) => a.kind === "plan");
  const [year, worst] = [study.unit.endsWith("a year"), study.answers.some((a) => a.worst !== null)];
  const onMap = (a: AnswerRow) => {
    showRun(a.run_id!, study.release);
    showResults({ scenario, measure: a.kind === "plan" ? "avoided_people_hours" : "mean_outage_h",
      // the system chosen, or the one where the answer changes most
      ...(system !== ALL ? { system } : a.change?.most_in ? { system: a.change.most_in } : {}) });
    setView("map");
  };
  return (
    <HTMLTable compact interactive className="answers">
      <thead>
        <tr>
          <th>Answer</th>
          {plans && <th>What it does</th>}
          <th>People-hours lost{year ? " a year" : ""}<span className="quiet"> and range</span></th>
          {worst && <th className="num" title="Mean of the worst 5% of the simulated worlds">In a bad case</th>}
          {study.answers.length > 1 && <th title="Measured world by world, on the same disasters">Compared with {study.against ? `“${study.against}”` : "the first"}</th>}
          <th />
        </tr>
      </thead>
      <tbody>
        {study.answers.map((a) => {
          const change = changeText(a.change);
          const openIt = () => a.computed && select({ type: "result", id: `${study.study_id}/${a.answer_id}`, release: null });
          return (
            <tr key={a.answer_id} className={a.answer_id === open ? "selected" : ""} aria-current={a.answer_id === open} onClick={openIt}>
              <td>
                <button className="link strong" disabled={!a.computed}>{a.title}</button>
                {a.method_title !== a.title && <span className="under quiet">{a.method_title}</span>}
              </td>
              {plans && <td>{planText(a) || <span className="quiet">–</span>}{a.cost !== null && <span className="under quiet">Cost: {count(a.cost)} {study.limits.unit}</span>}</td>}
              <td><Loss row={a} most={most} /></td>
              {worst && <td className="num">{a.worst === null ? "–" : rounded(a.worst)}</td>}
              {study.answers.length > 1 && <td><b className={`change ${change.tone}`}>{change.main || "–"}</b>{change.about && <span className="under quiet">{change.about}</span>}{whereText(a.change) && <span className="under quiet">{whereText(a.change)}</span>}</td>}
              <td className="num">{a.run_id && <Button size="small" icon="map" text="Map" aria-label={`Show ${a.title} on the map`} onClick={(e) => {
                e.stopPropagation();
                onMap(a);
              }} />}</td>
            </tr>
          );
        })}
      </tbody>
    </HTMLTable>
  );
}

/** What the open answer says: the actions of a plan, or the values of a finding. */
function Content({ study, row }: { study: Study; row: AnswerRow }) {
  const { select } = useWorkspace();
  const { data, error } = useAnswer(study.study_id, row.readable ? row.answer_id : null);
  const o = row.objective;
  return (
    <section className="page-section" aria-label={`Answer: ${row.title}`}>
      <h2>{row.title}</h2>
      {row.notes.map((n) => <Callout key={n} compact intent="warning" className="note">{n}</Callout>)}
      {o && <p><b>What the method itself optimised:</b> {o.name}, {rounded(o.value)} {o.unit}. <span className="quiet">In its own terms: only the lab's figures above can be compared.</span></p>}
      {error && <p className="quiet">{error.message}</p>}
      {row.kind !== "simulation" && !row.readable && <p className="quiet"><Icon icon="lock" size={12} /> Which assets it names is restricted: they are the ones whose failure would hurt most. Its effect by commune is on the map.</p>}
      {row.readable && !data && !error && <Spinner size={18} />}
      {data && data.actions.length > 0 && (
        <HTMLTable compact interactive className="content">
          <thead><tr><th>Action</th><th>Asset</th>{data.actions.some((a) => a.hours) && <th className="num">Hours</th>}</tr></thead>
          <tbody>
            {data.actions.map((a) => (
              <tr key={a.action + a.asset} onClick={() => select({ type: a.type, id: a.asset, release: study.release })}>
                <td>{actionLabel(a.action)}</td><td><button className="link">{a.title}</button></td>
                {data.actions.some((x) => x.hours) && <td className="num">{a.hours ?? ""}</td>}
              </tr>
            ))}
          </tbody>
        </HTMLTable>
      )}
      {data?.finding && (
        <>
          <p>{data.finding.title}: {data.finding.value_name}{data.finding.unit && `, ${data.finding.unit}`}</p>
          <HTMLTable compact className="content">
            <thead><tr>{Object.keys(data.finding.rows[0] ?? {}).map((c) => <th key={c}>{formatValue("", c)}</th>)}</tr></thead>
            <tbody>{data.finding.rows.map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j}>{typeof v === "number" ? rounded(v) : v}</td>)}</tr>)}</tbody>
          </HTMLTable>
        </>
      )}
      {data && data.total > (data.finding?.rows.length ?? data.actions.length) && <p className="quiet">The first of {count(data.total)}.</p>}
    </section>
  );
}

function Rules({ study }: { study: Study }) {
  const { select } = useWorkspace();
  const limits = limitsText(study.limits);
  return (
    <section className="page-section">
      <h2>How the answers are judged</h2>
      <ul>
        <li>The lab simulates every answer on the <b>same disasters</b>{study.simulation && <>: {count(study.simulation.worlds)} simulated worlds for each scenario</>}. Two answers differ by what they do, not by the disasters drawn.</li>
        {study.actions.length > 0 && <li>A plan may {study.actions.map((a) => ACTIONS[a]?.may ?? actionLabel(a).toLowerCase()).join(", or ")}{limits && <>; {limits}</>}.</li>}
        <li>The range after a figure holds 90% of the results when the uncertain inputs vary.</li>
        {study.assumptions.length > 0 && <li>Assumed: {study.assumptions.map((a) => <button key={a} className="link tagged" onClick={() => select({ type: "assumption", id: a, release: null })}>{a}</button>)}</li>}
      </ul>
    </section>
  );
}

function Computed({ study }: { study: Study }) {
  const { select } = useWorkspace();
  const ran = study.answers.filter((a) => a.run_id);
  if (!ran.length) return null;
  return (
    <section className="page-section">
      <h2>How it was computed</h2>
      <HTMLTable compact className="content">
        <thead><tr><th>Answer</th><th>Run</th><th className="num">Simulated worlds</th><th className="num">Method took</th><th className="num">Simulation took</th><th>Computed</th></tr></thead>
        <tbody>
          {ran.map((a) => (
            <tr key={a.answer_id}>
              <td>{a.title}</td>
              <td><button className="link" onClick={() => select({ type: "run", id: a.run_id!, release: null })}>{a.run_id}</button></td>
              <td className="num">{count(a.worlds)}</td><td className="num">{took(a.solve_s) || "–"}</td><td className="num">{took(a.evaluate_s)}</td>
              <td>{formatValue("created_at", a.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </HTMLTable>
    </section>
  );
}

function Add({ study }: { study: Study }) {
  const waiting = study.answers.filter((a) => !a.computed);
  const plan = study.actions.length > 0;
  const run = "uv run resilink studies";
  return (
    <section className="page-section">
      <h2>Add an answer</h2>
      <p>Any program, or a spreadsheet, can answer this study. In a terminal, from the lab's folder:</p>
      {waiting.length > 0 && <Command about={`Compute what is missing: ${waiting.map((a) => a.title).join(", ")}`}>{`${run} compute ${study.study_id}`}</Command>}
      <Command about="1. Get the data as CSV files, with a guide">{`${run} export ${study.study_id}`}</Command>
      <Command about={plan ? "2. Bring back a list of actions: it is checked, then judged like the others" : "2. Bring back your figures"}>
        {`${run} import ${study.study_id} ${plan ? "my_plan.csv" : "my_result.csv"} --title "My answer"`}
      </Command>
    </section>
  );
}

export function StudyPage({ id, answer }: { id: string; answer: string | null }) {
  const { release, run, scenario: shown, system: seen, select } = useWorkspace();
  const [scenario, setScenario] = useState("");
  const [system, setSystem] = useState(ALL);
  const { data: study, error, isPlaceholderData } = useStudy(id, scenario, system);
  if (error) return <NonIdealState icon="warning-sign" title="This study cannot be shown" description={error.message} />;
  if (!study) return <NonIdealState icon={<Spinner />} title="Comparing the answers" />;
  if (study.origin === "problem") return <NonIdealState icon="warning-sign" title={study.title} description={`This study cannot be read: ${study.problem}`} />;
  const row = study.answers.find((a) => a.answer_id === answer);
  const mapped = study.answers.some((a) => a.run_id === run) && run !== "";
  const backTo = mapped && shown && shown !== study.scenario_id && study.scenarios.some((s) => s.scenario_id === shown);
  return (
    <article className={isPlaceholderData ? "page stale" : "page"}>
      <header>
        <button className="link quiet" onClick={() => select({ type: "question", id: study.question_id, release: null })}>{study.question}</button>
        <h1>{study.title}</h1>
        <p>{study.about}</p>
        <Tag minimal icon="box">{study.release}</Tag>
        {study.release !== release && <span className="quiet"> Its maps open on this data.</span>}
      </header>
      {study.scenarios.length > 0 && (
        <div className="page-controls">
          <label>When <HTMLSelect aria-label="Scenario" value={scenario || study.scenario_id} onChange={(e) => setScenario(e.currentTarget.value)}
            options={study.scenarios.map((s) => ({ value: s.scenario_id, label: s.title }))} /></label>
          <label>For <HTMLSelect aria-label="System" value={system} onChange={(e) => setSystem(e.currentTarget.value)}
            options={[{ value: ALL, label: "All systems" }, ...study.systems.map((s) => ({ value: s, label: SYSTEMS[s]?.label ?? s }))]} /></label>
          {backTo && <Button size="small" variant="minimal" text="As on the map" onClick={() => {
            setScenario(shown);
            setSystem(seen);
          }} />}
          {isPlaceholderData && <Spinner size={16} />}
        </div>
      )}
      <Answers study={study} open={answer} scenario={scenario || study.scenario_id} system={system} />
      {row ? <Content key={row.answer_id} study={study} row={row} />
        : study.answers.length > 1 && <p className="quiet">Click an answer to see what it says. <Tooltip content="These are model estimates for research, not a recommendation." placement="bottom"><Icon icon="info-sign" size={13} /></Tooltip></p>}
      <Rules study={study} />
      <Computed study={study} />
      {study.takes_answers && <Add study={study} />}
    </article>
  );
}
