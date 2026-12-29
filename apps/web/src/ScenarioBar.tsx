import { Button, Callout, Classes, HTMLSelect, HTMLTable, InputGroup, Menu, MenuDivider, MenuItem, PopoverNext, Spinner, Tooltip } from "@blueprintjs/core";
import { useState } from "react";
import type { MeasureId, Run, Scenario } from "./api";
import { formatValue, SYSTEMS } from "./labels";
import { usePlaceResults, useRuns, useShown, useSources } from "./queries";
import { isAvoided, measured, named, range, rounded, runDate, runTitle } from "./results";
import { useWorkspace, YEAR } from "./store";

const count = (n: number | null | undefined) => (n ?? 0).toLocaleString("en-GB");

/** The past runs of the territory. Choosing one shows its results, on the data it was made on. */
function Runs({ text }: { text: string }) {
  const { run, release, showRun } = useWorkspace();
  const { data, error } = useRuns();
  const item = (r: Run) => (
    <MenuItem key={r.run_id} roleStructure="listoption" selected={r.run_id === run} multiline
      text={<>
        <span className="source-title">{runTitle(r)}, {runDate(r)}{r.plan && ", with a plan"}</span>
        <span className="source-about">
          {count(r.scenarios)} scenarios, {count(r.worlds)} simulated worlds · {r.experiment}
          {r.release !== release && <><br />Made on {r.release}: the whole screen moves to that data</>}
        </span>
      </>}
      onClick={() => showRun(r.run_id, r.release)} />
  );
  return (
    <PopoverNext placement="top-start" content={
      <Menu className="links-menu" aria-label="Runs" role="listbox">
        <MenuDivider title="Past runs, newest first" />
        {data?.map(item)}
        {error && <li className="quiet pad">{error.message}</li>}
        {data && !data.length && <li className="quiet pad">No run on this territory yet. Start one with <code className={Classes.CODE}>resilink run</code></li>}
      </Menu>
    }>
      <Button size="small" icon="play" endIcon="caret-up" text={text} variant={run ? "minimal" : "outlined"} aria-label={`Run: ${text}`} />
    </PopoverNext>
  );
}

function about(s: Scenario): string {
  if (!s.event) return "";
  const often = s.annual_rate ? `once in ${Math.round(1 / s.annual_rate)} years` : "";
  return [s.area_ha ? `${count(Math.round(s.area_ha))} ha burnt` : "", often && `counted ${often}`].filter(Boolean).join(" · ");
}

function Scenarios() {
  const { showResults } = useWorkspace();
  const { data, title, id } = useShown();
  const [words, setWords] = useState("");
  const [open, setOpen] = useState(false);
  if (!data) return null;
  const found = data.scenarios.filter((s) => named(s.title, words));
  const pick = (scenario: string) => {
    showResults({ scenario });
    setOpen(false);
  };
  const lost = (value: number | undefined) => (value ? `${rounded(value)}` : "none");
  return (
    <PopoverNext className="title-of" placement="top-start" isOpen={open} onInteraction={setOpen} onClosed={() => setWords("")} content={
      <div className="scenarios">
        <InputGroup leftIcon="search" size="small" autoFocus placeholder="A place, a year, a return period" aria-label="Find a scenario"
          value={words} onChange={(e) => setWords(e.target.value)} />
        <p className="scenarios-head quiet"><span>Scenario</span><span>People-hours lost, all systems</span></p>
        <Menu aria-label="Scenarios" role="listbox">
          {data.year && !words && (
            <MenuItem roleStructure="listoption" selected={id === YEAR} text="An average year" labelElement={lost(data.year.all?.value)} onClick={() => pick(YEAR)} />
          )}
          {found.map((s) => (
            <MenuItem key={s.scenario_id} roleStructure="listoption" selected={id === s.scenario_id} multiline
              text={<><span className="source-title">{s.title}</span>{s.event && <span className="source-about">{about(s)}</span>}</>}
              labelElement={lost(s.loss.all?.value)} onClick={() => pick(s.scenario_id)} />
          ))}
          {!found.length && <li className="quiet pad">No scenario matches.</li>}
        </Menu>
      </div>
    }>
      <Button size="small" endIcon="caret-up" variant="minimal" text={<b>{title}</b>} aria-label={`Scenario: ${title}`} />
    </PopoverNext>
  );
}

/** The communes that lose most, one click from their panel. */
function MostAffected() {
  const { select, setView, release } = useWorkspace();
  const [open, setOpen] = useState(false);
  const { system, measures } = useShown();
  const { data, error } = usePlaceResults(system, undefined, open);
  return (
    <PopoverNext placement="top-end" isOpen={open} onInteraction={setOpen} content={
      <div className="affected">
        {!data && !error && <Spinner size={20} className="pad" />}
        {error && <p className="quiet pad">{error.message}</p>}
        {data && !data.places.length && <p className="quiet pad">No commune loses this service.</p>}
        {data && data.places.length > 0 && (
          <HTMLTable compact interactive>
            <thead><tr><th>Commune</th>{measures?.map((m) => <th key={m.id} className="num" title={m.unit}>{m.label}</th>)}</tr></thead>
            <tbody>
              {data.places.map((p) => (
                <tr key={p.id} onClick={() => {
                  select({ type: "commune", id: p.commune, release });
                  setView("map");
                  setOpen(false);
                }}>
                  <td><button className="link">{p.name}</button></td>
                  {measures?.map((m) => <td key={m.id} className="num">{measured(m, p[m.id])}</td>)}
                </tr>
              ))}
            </tbody>
          </HTMLTable>
        )}
        {data && data.affected > data.places.length && <p className="quiet pad">The worst {data.places.length} of {count(data.affected)} communes that lose this service.</p>}
      </div>
    }>
      <Button size="small" icon="sort-desc" variant="minimal" text="Most affected" />
    </PopoverNext>
  );
}

function About() {
  const { select, setLinks, links } = useWorkspace();
  const { data } = useShown();
  const { data: sources } = useSources();
  if (!data) return null;
  const own = sources?.sources.find((s) => s.id === `run:${data.run_id}` && !s.problem);
  return (
    <PopoverNext placement="top-end" content={
      <div className="about-run">
        <p><b>{data.experiment}</b>, computed {formatValue("finished_at", data.finished_at)} from {count(data.worlds)} simulated worlds on {data.release}.</p>
        <p>These are model estimates for research{data.maturity === "experimental" ? ", still experimental" : ""}. A disruption is an outage of more than {data.disruption_h} h.
          The range after a figure holds 90% of the results when the uncertain inputs vary.</p>
        <p>The results use the links between systems that this run was given, not the ones chosen above the map.</p>
        <div className="actions">
          {data.plan?.study && <Button size="small" icon="comparison" text="Open its study" onClick={() => select({ type: "study", id: data.plan!.study!, release: null })} />}
          <Button size="small" icon="play" text="Open the run" onClick={() => select({ type: "run", id: data.run_id, release: null })} />
          {own && <Button size="small" icon="flow-branch" text={links === own.id ? "Its links are shown" : "Show its links"} disabled={links === own.id} onClick={() => setLinks(own.id)} />}
        </div>
      </div>
    }>
      <Button size="small" icon="info-sign" variant="minimal" aria-label="About these results" />
    </PopoverNext>
  );
}

/** The bar under the map: a run, one of its scenarios, a system, a measure. The map and the object panel follow. */
export function ScenarioBar() {
  const { run, showResults } = useWorkspace();
  const { data: runs } = useRuns();
  const shown = useShown();
  const { data, error, loss, avoided, system, measure, measures, yearly } = shown;
  const ofPlan = !!measure && isAvoided(measure); // the figures say the same thing as the map
  const known = runs?.find((r) => r.run_id === run);
  if (!run)
    return (
      <section className="scenario-bar off" aria-label="Results">
        <Runs text="Show the results of a run" />
        <span className="quiet">Who loses service in a flood or a fire, on the map</span>
      </section>
    );
  return (
    <section className="scenario-bar" aria-label="Results">
      <div className="scenario-line">
        <Runs text={known ? `${runTitle(known)}${known.plan ? ", with a plan" : ""}` : "Run"} />
        <Scenarios />
        <span className="grow" />
        {measure && (
          <HTMLSelect minimal aria-label="Measure" value={measure.id} onChange={(e) => showResults({ measure: e.currentTarget.value as MeasureId })}
            options={measures!.map((m) => ({ value: m.id, label: m.label }))} />
        )}
        {data && <MostAffected />}
        <About />
        <Tooltip content="Hide the results" placement="top">
          <Button size="small" icon="cross" variant="minimal" aria-label="Hide the results" onClick={() => showResults({ run: "", scenario: "" })} />
        </Tooltip>
      </div>
      {error && <Callout compact intent="warning">{error.message}</Callout>}
      {!data && !error && <Spinner size={18} className="pad" />}
      {data && !error && (
        <div className="systems" role="radiogroup" aria-label="System">
          {data.systems.map((s) => {
            const band = (ofPlan ? avoided : loss)?.[s];
            return (
              <button key={s} role="radio" aria-checked={s === system} className={s === system ? "system active" : "system"} onClick={() => showResults({ system: s })}>
                <span><i className="dot" style={{ background: SYSTEMS[s]?.color }} /> {SYSTEMS[s]?.label ?? s}</span>
                <strong>{band?.value ? `${rounded(band.value)} people-hours` : ofPlan ? "Nothing avoided" : "Nothing lost"}</strong>
                <span className="quiet">{band?.value ? `${ofPlan ? "avoided" : "lost"}${yearly ? " a year" : ""}, ${range(band)}` : " "}</span>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
