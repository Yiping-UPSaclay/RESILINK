import { Button, ButtonGroup, Callout, HTMLTable, Icon, Section, SectionCard, Spinner, Tag, Tooltip } from "@blueprintjs/core";
import { useState } from "react";
import type { Brief, DependencySource, LabObject, ObjectLink } from "./api";
import { Difference, Known, useSourceInUse } from "./LinksFrom";
import { CODES, formatValue, inOrder, percent, propertyLabel, SYSTEMS, typeInfo } from "./labels";
import { useLinked, useObject, useOntology, usePlaceResults, useRunOf, useShown, useSources } from "./queries";
import { inBrief, measured } from "./results";
import { refKey, useWorkspace, type Exploration, type View } from "./store";

function Linked({ o }: { o: Brief }) {
  const { select, hover } = useWorkspace();
  const ref = { type: o.type, id: o.id, release: o.release };
  const p = typeof o.p === "number" ? o.p : null;
  return (
    <button className="linked" onClick={() => select(ref)} onMouseEnter={() => hover(ref)} onMouseLeave={() => hover(null)}>
      <i className="dot" style={{ background: SYSTEMS[String(o.summary.layer)]?.color ?? typeInfo(o.type).color }} />
      <span className="row-title">{o.title}</span>
      {o.basis === "known" && <Known />}
      {p !== null && (
        <span className="chance" title={`Link probability ${percent(p)}`}>
          <i style={{ width: `${Math.max(p * 100, 2)}%` }} />
          <b>{percent(p)}</b>
        </span>
      )}
    </button>
  );
}

function Links({ obj, link }: { obj: LabObject; link: ObjectLink }) {
  const [all, setAll] = useState(false);
  const more = useLinked(obj, link.link, link.direction, all);
  const shown = all && more.data ? more.data.objects : link.sample;
  const count = link.count ?? 0;
  return (
    <Section compact collapsible collapseProps={{ defaultIsOpen: link.target_type !== "release" && link.target_type !== "source" }}
      title={link.label.charAt(0).toUpperCase() + link.label.slice(1)}
      icon={typeInfo(link.target_type).icon} rightElement={<Tag minimal round>{link.hidden ? "hidden" : count.toLocaleString("en-GB")}</Tag>}>
      <SectionCard padded={false}>
        {link.hidden && <p className="quiet pad">{link.hidden}</p>}
        {shown.map((o) => <Linked key={refKey(o)} o={o} />)}
        {!all && count > link.sample.length && (
          <button className="link pad" onClick={() => setAll(true)}>
            Show {count > 100 ? "the first 100" : `all ${count}`}
          </button>
        )}
        {all && more.isPending && <Spinner size={16} className="pad" />}
      </SectionCard>
    </Section>
  );
}

const STARTS: { text: string; icon: "cell-tower" | "offline" | "warning-sign" | "help" | "flow-branch"; go: Partial<Exploration>; view: View }[] = [
  { text: "Questions the lab can answer", icon: "help", go: { type: "study", query: "", filters: {} }, view: "page" },
  { text: "Mobile sites on the map", icon: "cell-tower", go: { type: "asset", query: "", filters: { class: ["mobile_site"] } }, view: "map" },
  { text: "Primary substations", icon: "offline", go: { type: "asset", query: "", filters: { class: ["sub_primary"] } }, view: "map" },
  { text: "Flood scenarios and past fires", icon: "warning-sign", go: { type: "hazard_scenario", query: "", filters: {} }, view: "map" },
  { text: "Who relies on whom: rules, files, models", icon: "flow-branch", go: { type: "dependency_source", query: "", filters: {} }, view: "table" },
];

function Start() {
  const { explore, setView } = useWorkspace();
  return (
    <div className="start">
      <h2>Start here</h2>
      <p className="quiet">Click anything on the map, in the list or in the table. Its details and links open in this panel.</p>
      {STARTS.map((s) => (
        <Button key={s.text} fill alignText="start" variant="outlined" icon={s.icon} text={s.text} onClick={() => {
          explore(s.go);
          setView(s.view);
        }} />
      ))}
      <p className="quiet">Press <kbd className="bp6-key">/</kbd> to search across everything.</p>
    </div>
  );
}

/** The object as a source of links on this release: a dependency source, or a run whose links were kept. */
function useAsSource(obj: LabObject | undefined) {
  const { data } = useSources();
  const id = obj?.type === "run" ? `run:${obj.id}` : obj?.type === "dependency_source" ? obj.id : null;
  return data?.sources.find((s) => s.id === id);
}

/** Makes every panel show the links of this source. */
function UseLinks({ source }: { source: DependencySource }) {
  const { setLinks } = useWorkspace();
  const now = useSourceInUse();
  return (
    <Button size="small" icon={source === now ? "tick" : "flow-branch"} text={source === now ? "Links in use" : "Use these links"}
      active={source === now} disabled={!!source.problem} onClick={() => setLinks(source.default ? "" : source.id)} />
  );
}

/** What the chosen run says of a commune, for every system. */
function ResultsHere({ code }: { code: string }) {
  const { data, title, measures, error } = useShown();
  return (
    <Section compact collapsible title="Results here" icon="play">
      <SectionCard padded={false}>
        {!data && <p className="quiet pad">{error?.message ?? "Choose a run in the bar under the map to see what happens here in a flood or a fire."}</p>}
        {data && measures && (
          <>
            <p className="quiet pad">{title}</p>
            <HTMLTable compact className="properties by-system">
              <thead><tr><th>System</th>{inBrief(measures).map((m) => <th key={m.id} title={m.unit}>{m.label}</th>)}</tr></thead>
              <tbody>{data.systems.map((s) => <SystemHere key={s} system={s} code={code} />)}</tbody>
            </HTMLTable>
          </>
        )}
      </SectionCard>
    </Section>
  );
}

function SystemHere({ system, code }: { system: string; code: string }) {
  const { measures } = useShown();
  const { data, error } = usePlaceResults(system, code);
  const place = data?.places[0];
  return (
    <tr>
      <th scope="row">{SYSTEMS[system]?.label ?? system}</th>
      {inBrief(measures ?? []).map((m) => <td key={m.id} title={error?.message}>{error ? "–" : !data ? "…" : place ? measured(m, place[m.id]) : "0"}</td>)}
    </tr>
  );
}

/** Puts a run on the map, or what a run says a flood or a fire does. */
function ShowResults({ obj }: { obj: LabObject }) {
  const { run, showRun, showResults, select, setView } = useWorkspace();
  const { id } = useShown();
  const found = useRunOf(obj.type === "hazard_scenario" ? obj : null);
  if (obj.type === "run") {
    const on = run === obj.id;
    return <Button size="small" icon={on ? "tick" : "map"} active={on} text={on ? "Results shown" : "Show results"} onClick={() => {
      if (!on) showRun(obj.id, String(obj.properties.release));
      setView("map");
    }} />;
  }
  const on = found.run === run && id === obj.id;
  const elsewhere = !!found.run && found.release !== obj.release;
  return (
    <Tooltip placement="bottom" content={!found.run && !found.isPending ? "No run has simulated it yet"
      : `Who loses service when this happens, as simulated${elsewhere ? ` on ${found.release}: the whole screen moves to that data` : ""}`}>
      <Button size="small" icon={on ? "tick" : "play"} active={on} disabled={!found.run} text={on ? "Results shown" : "Show results"} onClick={() => {
        if (found.run !== run) showRun(found.run, found.release);
        if (elsewhere) select({ type: obj.type, id: obj.id, release: found.release });
        showResults({ scenario: obj.id });
        setView("map");
      }} />
    </Tooltip>
  );
}

export function ObjectPanel() {
  const { selected, past, future, back, forward, select, view, setView } = useWorkspace();
  const { data: obj, error, isPending } = useObject(selected);
  const { data: onto } = useOntology();
  const [copied, setCopied] = useState(false);
  const source = useAsSource(obj);
  const place = obj?.geometry?.lon != null;
  const rows = obj ? inOrder(obj.properties, onto, obj.type)
    .filter(([k]) => !(CODES.has(k) && ["study", "result", "method", "question", "paper", "benchmark_score"].includes(obj.type)))
    .map(([k, v]) => [k, formatValue(k, v, onto?.class_labels)] as const).filter(([, v]) => v !== "") : [];
  const kind = obj && (formatValue("class", obj.properties.class, onto?.class_labels) || obj.label);
  return (
    <aside className="object" aria-label="Selected object">
      <header className="panel-head">
        <ButtonGroup variant="minimal">
          <Button size="small" icon="arrow-left" aria-label="Previous object" disabled={!past.length} onClick={back} />
          <Button size="small" icon="arrow-right" aria-label="Next object" disabled={!future.length} onClick={forward} />
        </ButtonGroup>
        <span className="grow" />
        {selected && <Button size="small" variant="minimal" icon="cross" aria-label="Close" onClick={() => select(null)} />}
      </header>
      {!selected && <Start />}
      {selected && error && <Callout intent="warning" className="pad" title="This object cannot be shown">{error.message}</Callout>}
      {selected && isPending && !error && <Spinner size={28} className="pad" />}
      {selected && obj && (
        <div className="object-body" key={refKey(selected)}>
          <div className="object-title">
            <Icon icon={typeInfo(obj.type).icon} size={20} color={SYSTEMS[String(obj.properties.layer)]?.color ?? typeInfo(obj.type).color} />
            <div>
              <h1>{obj.title}</h1>
              <span className="quiet">{kind}</span> <Tag minimal intent={obj.tier === "public" ? "success" : "warning"}>{obj.tier}</Tag>
            </div>
          </div>
          <div className="actions">
            <Tooltip content={place ? "Show it on the map with what it is linked to" : "It has no position"} placement="bottom">
              <Button size="small" icon="map-marker" text="Map" disabled={!place} active={view === "map" && place}
                onClick={() => {
                  setView("map");
                  dispatchEvent(new CustomEvent("resilink:centre"));
                }} />
            </Tooltip>
            <Button size="small" icon="graph" text="Connections" active={view === "graph"} onClick={() => setView("graph")} />
            {(obj.type === "run" || obj.type === "hazard_scenario") && <ShowResults obj={obj} />}
            {source && <UseLinks source={source} />}
            <Button size="small" icon={copied ? "tick" : "link"} text={copied ? "Copied" : "Copy link"} onClick={() => {
              void navigator.clipboard.writeText(location.href).then(() => {
                setCopied(true);
                setTimeout(() => setCopied(false), 1500);
              });
            }} />
          </div>
          {obj.type === "commune" && <ResultsHere code={obj.id} />}
          <Section compact collapsible title="Properties" icon="properties">
            <SectionCard padded={false}>
              <HTMLTable compact className="properties">
                <tbody>
                  {rows.map(([k, v]) => (
                    <tr key={k}>
                      <th scope="row">{propertyLabel(k)}</th>
                      <td>{/^https?:\/\//.test(v) ? <a href={v} target="_blank" rel="noreferrer">{v}</a> : v}</td>
                    </tr>
                  ))}
                  <tr><th scope="row">Identifier</th><td><code>{obj.id}</code></td></tr>
                </tbody>
              </HTMLTable>
            </SectionCard>
          </Section>
          {source && !source.default && !source.problem && <Difference id={source.id} />}
          {obj.links.filter((l) => l.count || l.hidden).map((l) => <Links key={`${l.link}.${l.direction}`} obj={obj} link={l} />)}
        </div>
      )}
    </aside>
  );
}
