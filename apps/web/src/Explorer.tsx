import { Button, Callout, Checkbox, InputGroup, NonIdealState, NonIdealStateIconSize, Spinner, Tag } from "@blueprintjs/core";
import { useEffect, useRef, useState } from "react";
import { Plus } from "./Add";
import type { Brief } from "./api";
import { WAYS, type Way } from "./studies";
import { colorOf, formatValue, LATEST_FIRST, propertyLabel, typeInfo } from "./labels";
import { useObjectSet, useOntology } from "./queries";
import { refKey, sameRef, useWorkspace } from "./store";

const OPEN_AT_FIRST = 2; // filter groups shown open: the others are one click away

function Filter({ property, values, startOpen }: {
  property: string; values: { value: string; count: number }[]; startOpen: boolean;
}) {
  const { filters, toggleFilter } = useWorkspace();
  const { data: onto } = useOntology();
  const chosen = filters[property] ?? [];
  const [open, setOpen] = useState(startOpen);
  const [all, setAll] = useState(false);
  const listed = values.filter((v) => v.value !== ""); // every choice stays, with what it would give
  if (LATEST_FIRST.has(property)) listed.sort((a, b) => Number(!a.count) - Number(!b.count) || b.value.localeCompare(a.value));
  const shown = all ? listed : listed.filter((v, i) => i < 5 || chosen.includes(v.value));
  if (!listed.length) return null;
  return (
    <section className="filter">
      <button className="filter-head" aria-expanded={open || chosen.length > 0} onClick={() => setOpen(!open)}>
        <span>{propertyLabel(property)}</span>
        {chosen.length > 0 && <Tag round minimal intent="primary">{chosen.length}</Tag>}
        <span className={`caret bp6-icon-standard bp6-icon-${open || chosen.length ? "chevron-down" : "chevron-right"}`} />
      </button>
      {(open || chosen.length > 0) && (
        <>
          {shown.map((v) => (
            <Checkbox key={v.value} checked={chosen.includes(v.value)} onChange={() => toggleFilter(property, v.value)}
              disabled={!v.count && !chosen.includes(v.value)} title={v.count ? undefined : "None with the other choices"}>
              {(property === "layer" || property === "hazard") && <i className="dot" style={{ background: colorOf(v.value) }} />}
              <span className="filter-value">{formatValue(property, v.value, onto?.class_labels)}</span>
              <span className="count">{v.count.toLocaleString("en-GB")}</span>
            </Checkbox>
          ))}
          {(all ? listed.length > 5 : listed.length > shown.length) && (
            <button className="link" onClick={() => setAll(!all)}>{all ? "Fewer" : `${listed.length - shown.length} more`}</button>
          )}
        </>
      )}
    </section>
  );
}

function Row({ o }: { o: Brief }) {
  const { selected, hovered, select, hover } = useWorkspace();
  const { data: onto } = useOntology();
  const on = sameRef(o, selected);
  const self = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (on) self.current?.scrollIntoView({ block: "nearest" });
  }, [on]);
  const kind = formatValue("class", o.summary.class, onto?.class_labels);
  const under = [kind && !o.title.startsWith(kind) ? kind : "", o.summary.operator, o.summary.commune,
    o.summary.area_ha ? `${formatValue("area_ha", o.summary.area_ha)} burnt` : "", o.summary.return_period_y ? formatValue("set_id", o.summary.set_id) : ""]
    .filter((x) => x && !o.title.includes(String(x)));
  if (o.type === "study") under.push(formatValue("release", o.summary.release), `${o.summary.computed} of ${o.summary.answers} answers computed`);
  if (o.type === "method") under.push(WAYS[o.summary.way as Way]?.label ?? "", o.summary.question ?? "");
  if (o.type === "method" && o.summary.origin === "this computer") under.push("Added here");
  if (o.type === "paper") under.push(o.summary.short ?? "");
  if (o.type === "result") under.push(o.summary.study ?? "");
  const when = ["finished_at", "computed_at", "created_at"].find((k) => o.summary[k]);
  if (when) under.push(formatValue(when, o.summary[when]), formatValue("release", o.summary.release));
  return (
    <button ref={self} className={`row${on ? " selected" : ""}${sameRef(o, hovered) ? " hovered" : ""}`}
      aria-current={on} onClick={() => select({ type: o.type, id: o.id, release: o.release })}
      onMouseEnter={() => hover({ type: o.type, id: o.id, release: o.release })} onMouseLeave={() => hover(null)}>
      <i className="dot" style={{ background: colorOf(o.summary.layer ?? o.summary.hazard, typeInfo(o.type).color) }} />
      <span className="row-text">
        <span className="row-title">{o.title}</span>
        <span className="row-under">{under.filter(Boolean).join(" · ") || o.id}</span>
      </span>
    </button>
  );
}

export function Explorer() {
  const { type, query, filters, explore } = useWorkspace();
  const { data: onto } = useOntology();
  const set = useObjectSet();
  const [text, setText] = useState(query);
  useEffect(() => setText(query), [query, type]);
  useEffect(() => {
    if (text === query) return;
    const t = setTimeout(() => explore({ query: text }), 250);
    return () => clearTimeout(t);
  }, [text, query, explore]);
  const kind = onto?.types.find((t) => t.id === type);
  const first = set.data?.pages[0];
  const objects = set.data?.pages.flatMap((p) => p.objects) ?? [];
  const filtered = query !== "" || Object.keys(filters).length > 0;
  return (
    <aside className="explorer" aria-label="Explorer">
      <header className="panel-head">
        <h2>{typeInfo(type).plural}</h2>
        <span className="quiet">{first ? first.total.toLocaleString("en-GB") : ""}</span>
        <span className="grow" />
        {filtered && <Button size="small" variant="minimal" text="Clear" onClick={() => explore({ query: "", filters: {} })} />}
        {(type === "study" || type === "method") && <Plus what={type} large />}
      </header>
      {kind && <p className="about quiet">{kind.description}</p>}
      <div className="pad-x">
        <InputGroup leftIcon="filter" size="small" placeholder={`Filter ${typeInfo(type).plural.toLowerCase()} by words`}
          aria-label="Filter by words" value={text} onChange={(e) => setText(e.target.value)} />
      </div>
      {set.error && <Callout intent="warning" compact className="pad">{set.error.message}</Callout>}
      <div className="filters">
        {first && kind?.filters.map((p, i) => (
          <Filter key={`${type}.${p}`} property={p} values={first.facets[p] ?? []} startOpen={i < OPEN_AT_FIRST} />
        ))}
      </div>
      <div className="results" key={refKey({ type, id: query, release: JSON.stringify(filters) })}>
        {set.isPending && !set.error && <Spinner size={24} className="pad" />}
        {first && !first.total && (
          <NonIdealState icon="search" iconSize={NonIdealStateIconSize.SMALL} title="Nothing matches" description="Remove a filter or a word."
            action={<Button text="Clear filters" onClick={() => explore({ query: "", filters: {} })} />} />
        )}
        {objects.map((o) => <Row key={refKey(o)} o={o} />)}
        {set.hasNextPage && (
          <Button fill variant="minimal" text={`Show more of ${first?.total.toLocaleString("en-GB")}`}
            loading={set.isFetchingNextPage} onClick={() => void set.fetchNextPage()} />
        )}
      </div>
    </aside>
  );
}
