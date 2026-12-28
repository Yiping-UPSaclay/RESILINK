import { Button, Checkbox, NonIdealState, SegmentedControl, Spinner } from "@blueprintjs/core";
import { useQueryClient } from "@tanstack/react-query";
import cytoscape, { type Core, type StylesheetJson } from "cytoscape";
import dagre from "cytoscape-dagre";
import { useCallback, useEffect, useRef, useState } from "react";
import { callOp, type LabObject, type Ref } from "./api";
import { emptyGraph, lineageAsGraph, openInGraph, type Graph } from "./graph";
import type { Family } from "./labels";
import { useLineage, useObject, useOntology } from "./queries";
import { refKey, useWorkspace } from "./store";

cytoscape.use(dagre);

const stylesheet = (dark: boolean): StylesheetJson => {
  const text = dark ? "#f6f7f9" : "#1c2127";
  const back = dark ? "#1c2127" : "#f6f7f9";
  const line = dark ? "#8f99a8" : "#8f99a8";
  return [
    { selector: "node", style: {
      "background-color": "data(color)", width: 22, height: 22, label: "data(label)", color: text, "font-size": 11,
      "text-wrap": "wrap", "text-max-width": "165px", "text-valign": "bottom", "text-margin-y": 5, "line-height": 1.2,
      "text-background-color": back, "text-background-opacity": 0.85, "text-background-padding": "2px",
      "border-width": 0 } },
    { selector: "node[?more]", style: { shape: "round-rectangle", "background-opacity": 0.25 } },
    { selector: "node[?closed]", style: { "border-width": 2, "border-color": back, "outline-width": 1.5, "outline-color": "data(color)" } },
    { selector: "node.hovered", style: { "overlay-opacity": 0.12, "overlay-color": "#2d72d2" } },
    { selector: "node.selected", style: { width: 32, height: 32, "border-width": 3, "border-color": "#2d72d2", "font-weight": "bold" } },
    { selector: "edge", style: {
      width: "mapData(weight, 0, 1, 1, 7)", "line-color": line, "target-arrow-color": line, "target-arrow-shape": "triangle",
      "arrow-scale": 0.8, "curve-style": "bezier", label: "data(label)", "font-size": 9, color: dark ? "#abb3bf" : "#5f6b7c",
      "text-background-color": back, "text-background-opacity": 0.9, "text-background-padding": "2px" } },
    { selector: "edge[colors]", style: { "line-fill": "linear-gradient",
      "line-gradient-stop-colors": "data(colors)", "line-gradient-stop-positions": "15% 85%", "target-arrow-color": "data(end)" } },
  ] as StylesheetJson;
};

/** What the selected object is connected to. Double-click a node to open its own connections too. */
export function GraphView() {
  const { selected, hovered, hover, clearance, release, links, dark } = useWorkspace();
  const { data: onto } = useOntology();
  const { data: obj } = useObject(selected);
  const [mode, setMode] = useState<"connections" | "lineage">("connections");
  const [families, setFamilies] = useState<Set<Family>>(new Set(["infrastructure", "knowledge", "data"]));
  const [opened, setOpened] = useState<LabObject[]>([]);
  const lineage = useLineage(selected, mode === "lineage");
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const client = useQueryClient();

  useEffect(() => setOpened([]), [links]); // another source of links: a graph is never a mix of two
  // A selection made elsewhere starts a new graph; one made in the graph stays in it.
  useEffect(() => {
    if (!obj) return;
    setOpened((now) => {
      if (now.some((o) => refKey(o) === refKey(obj))) return now;
      const inGraph = cy.current?.getElementById(refKey(obj)).nonempty() ?? false;
      return inGraph && now.length ? now : [obj];
    });
  }, [obj]);

  const expand = useCallback(async (ref: Ref) => {
    const at = ref.release ?? release;
    const found = await client.fetchQuery({
      queryKey: ["object", clearance, ref.type, ref.id, at, links],
      queryFn: () =>
        callOp<LabObject>("objects.get", { type: ref.type, id: ref.id, release: at, dependencies: links || null }, clearance),
    });
    setOpened((now) => (now.some((o) => refKey(o) === refKey(found)) ? now : [...now, found]));
  }, [client, clearance, release, links]);

  let graph: Graph = emptyGraph();
  if (mode === "lineage") graph = lineage.data ? lineageAsGraph(lineage.data) : graph;
  else if (onto) for (const o of opened) graph = openInGraph(graph, o, onto.links, onto.class_labels, families);
  const shape = `${mode}|${links}|${[...graph.nodes.keys()].join()}|${graph.edges.size}`;
  const latest = useRef(graph);
  latest.current = graph;

  useEffect(() => {
    if (!box.current) return;
    const c = cytoscape({ container: box.current, minZoom: 0.15, maxZoom: 1.6 });
    cy.current = c;
    const refOf = (key: string) => latest.current.nodes.get(key)?.ref ?? null;
    c.on("tap", "node", (e) => {
      const ref = refOf(e.target.id());
      if (ref) useWorkspace.getState().select(ref);
    });
    c.on("dbltap", "node", (e) => {
      const ref = refOf(e.target.id());
      if (ref) void expand(ref);
    });
    c.on("mouseover", "node", (e) => useWorkspace.getState().hover(refOf(e.target.id())));
    c.on("mouseout", "node", () => useWorkspace.getState().hover(null));
    const watch = new ResizeObserver(() => c.resize());
    watch.observe(box.current);
    return () => {
      watch.disconnect();
      c.destroy();
      cy.current = null;
    };
  }, [expand]);

  useEffect(() => void cy.current?.style(stylesheet(dark)), [dark]);

  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    const g = latest.current;
    c.batch(() => {
      c.elements().filter((e) => !g.nodes.has(e.id()) && !g.edges.has(e.id())).remove();
      for (const n of g.nodes.values()) {
        const data = { id: n.key, label: `${n.title}\n${n.kind}`, color: n.color, more: n.ref === null, closed: !n.opened };
        const had = c.getElementById(n.key);
        if (had.nonempty()) had.data(data);
        else c.add({ group: "nodes", data });
      }
      for (const e of g.edges.values())
        if (c.getElementById(e.key).empty())
          c.add({ group: "edges", data: { id: e.key, source: e.from, target: e.to, label: e.label, weight: e.weight,
            ...(e.colors && { colors: e.colors, end: e.colors[1] }) } });
    });
    if (g.nodes.size)
      c.layout({ name: "dagre", rankDir: "LR", nodeSep: 62, rankSep: 170, padding: 40, fit: true, animate: true,
        animationDuration: 250 } as cytoscape.LayoutOptions).run();
  }, [shape]);

  useEffect(() => {
    const c = cy.current;
    if (!c) return;
    c.nodes().removeClass("selected hovered");
    if (selected) c.getElementById(refKey(selected)).addClass("selected");
    if (hovered) c.getElementById(refKey(hovered)).addClass("hovered");
  }, [selected, hovered, shape]);

  const toggle = (family: Family) =>
    setFamilies((now) => {
      const next = new Set(now);
      if (!next.delete(family)) next.add(family);
      return next;
    });
  return (
    <div className="graph-view">
      <div className="graph-bar">
        <SegmentedControl size="small" aria-label="Graph" value={mode} onValueChange={(v) => setMode(v as typeof mode)}
          options={[{ label: "Connections", value: "connections" }, { label: "Lineage", value: "lineage" }]} />
        {mode === "connections" && (
          <>
            <Checkbox inline checked={families.has("infrastructure")} label="Infrastructure" onChange={() => toggle("infrastructure")} />
            <Checkbox inline checked={families.has("knowledge")} label="Rules and evidence" onChange={() => toggle("knowledge")} />
            <Checkbox inline checked={families.has("data")} label="Data and runs" onChange={() => toggle("data")} />
          </>
        )}
        <span className="grow" />
        <Button size="small" variant="minimal" icon="zoom-to-fit" aria-label="Fit the graph" onClick={() => cy.current?.animate({ fit: { eles: cy.current.elements(), padding: 40 } }, { duration: 200 })} />
        {opened.length > 1 && obj && <Button size="small" variant="minimal" icon="reset" text="Start again from this object" onClick={() => setOpened([obj])} />}
      </div>
      <div className="graph-canvas" ref={box} data-nodes={graph.nodes.size} onMouseLeave={() => hover(null)} />
      {!selected && !graph.nodes.size && (
        <div className="overlay"><NonIdealState icon="graph" title="Choose an object" description="Its connections are drawn here. Pick one in the list, on the map or with the search." /></div>
      )}
      {selected && !graph.nodes.size && <div className="overlay"><Spinner /></div>}
      {graph.nodes.size > 0 && <p className="hint">Click a node to open it in the panel, double-click to draw its own connections.</p>}
      {mode === "lineage" && lineage.data && lineage.data.nodes.length <= 1 && <p className="hint">No lineage is recorded for this object.</p>}
    </div>
  );
}
