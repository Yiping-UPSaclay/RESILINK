// The connections graph, as data: objects are opened one after the other and their links accumulate. Kept apart from
// the drawing (GraphView) so it can be tested.
import type { LabObject, LineageGraph, LinkType, Ref, Value } from "./api";
import { formatValue, SYSTEMS, typeInfo, type Family } from "./labels";
import { refKey } from "./store";

export interface GraphNode {
  key: string;
  ref: Ref | null; // null: stands for further objects that are not drawn
  title: string;
  kind: string;
  type: string;
  color: string;
  opened: boolean;
}

export interface GraphEdge {
  key: string;
  from: string;
  to: string;
  label: string;
  weight: number;
  colors?: [string, string]; // a dependency: from the supporting system's colour to that of the one relying on it
}

export interface Graph {
  nodes: Map<string, GraphNode>;
  edges: Map<string, GraphEdge>;
}

export const emptyGraph = (): Graph => ({ nodes: new Map(), edges: new Map() });

export function nodeColor(type: string, properties: Record<string, Value>): string {
  return SYSTEMS[String(properties.layer)]?.color ?? typeInfo(type).color;
}

/** The graph with one more object opened: its links, a few objects behind each, and "+N more" for the rest. */
export function openInGraph(
  graph: Graph,
  obj: LabObject,
  links: LinkType[],
  classLabels: Record<string, string>,
  families: Set<Family>,
): Graph {
  const nodes = new Map(graph.nodes);
  const edges = new Map(graph.edges);
  const root = refKey(obj);
  const kindOf = (type: string, label: string, properties: Record<string, Value>) =>
    type === "asset" || type === "line" ? formatValue("class", properties.class, classLabels) || label : label;
  nodes.set(root, {
    key: root,
    ref: { type: obj.type, id: obj.id, release: obj.release },
    title: obj.title,
    kind: kindOf(obj.type, obj.label, obj.properties),
    type: obj.type,
    color: nodeColor(obj.type, obj.properties),
    opened: true,
  });
  for (const link of obj.links) {
    if (!link.count || !families.has(typeInfo(link.target_type).family)) continue;
    // A dependency goes the way the service does, as on the map: from what supports to what relies on it
    const depends = link.link === "relies_on";
    const known = links.find((l) => l.id === link.link);
    const name = (depends ? known?.reverse_label : known?.label) ?? link.label;
    const connect = (other: string, label: string, weight: number) => {
      const [from, to] = (link.direction === "forward") !== depends ? [root, other] : [other, root];
      const key = `${link.link}|${from}|${to}`;
      const edge: GraphEdge = { key, from, to, label, weight };
      if (depends) edge.colors = [nodes.get(from)!.color, nodes.get(to)!.color];
      edges.set(key, edge);
    };
    for (const item of link.sample) {
      const key = refKey(item);
      if (!nodes.has(key))
        nodes.set(key, {
          key,
          ref: { type: item.type, id: item.id, release: item.release },
          title: item.title,
          kind: kindOf(item.type, link.target_label, item.summary),
          type: item.type,
          color: nodeColor(item.type, item.summary),
          opened: false,
        });
      const p = typeof item.p === "number" ? item.p : null;
      connect(key, p === null ? name : `${name} ${formatValue("p", p)}`, p ?? 0.05);
    }
    const rest = link.count - link.sample.length;
    if (rest > 0) {
      const key = `more|${root}|${link.link}|${link.direction}`;
      nodes.set(key, {
        key,
        ref: null,
        title: `+${rest.toLocaleString("en-GB")} more`,
        kind: link.target_label,
        type: link.target_type,
        color: typeInfo(link.target_type).color,
        opened: true,
      });
      connect(key, name, 0.05);
    }
  }
  return { nodes, edges };
}

export function lineageAsGraph(lineage: LineageGraph): Graph {
  const g = emptyGraph();
  for (const n of lineage.nodes)
    g.nodes.set(n.node, {
      key: n.node,
      ref: n.id === null ? null : { type: n.type, id: n.id, release: n.release },
      title: n.title,
      kind: n.label,
      type: n.type,
      color: typeInfo(n.type).color,
      opened: n.node === lineage.root,
    });
  // Drawn as things flow: from what was used to what was made with it
  for (const e of lineage.edges) {
    const key = `${e.label}|${e.from}|${e.to}`;
    g.edges.set(key, { key, from: e.to, to: e.from, label: "", weight: 0.05 });
  }
  return g;
}
