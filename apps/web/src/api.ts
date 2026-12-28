// The lab's read operations over HTTP (apps/api). The workspace has no other access to data.

export interface Ref {
  type: string;
  id: string;
  release: string | null;
}

export type Value = string | number | boolean | null | string[];

export interface Brief extends Ref {
  title: string;
  summary: Record<string, Value>;
  lon?: number | null;
  lat?: number | null;
  p?: number | null;
  basis?: "known" | "rule" | null;
  rule_id?: string | null;
  mechanism?: string | null;
  distance_m?: number | null;
  role?: string | null;
}

export interface ObjectType {
  id: string;
  label: string;
  description: string;
  scope: "release" | null;
  properties: string[];
  filters: string[];
  geometry: boolean;
}

export interface LinkType {
  id: string;
  from: string;
  to: string;
  label: string;
  reverse_label: string;
  lineage: boolean;
}

export interface Ontology {
  types: ObjectType[];
  links: LinkType[];
  class_labels: Record<string, string>;
}

export interface ObjectSet {
  total: number;
  objects: Brief[];
  facets: Record<string, { value: string; count: number }[]>;
}

export interface Positions {
  total: number;
  shown: number;
  bounds: [number, number, number, number] | null;
  ids: string[];
  titles: string[];
  groups: string[];
  lon: number[];
  lat: number[];
}

export type Direction = "forward" | "reverse";

export interface ObjectLink {
  link: string;
  direction: Direction;
  label: string;
  target_type: string;
  target_label: string;
  lineage: boolean;
  count: number | null;
  hidden?: string;
  sample: Brief[];
}

export interface LabObject extends Ref {
  label: string;
  title: string;
  tier: string;
  description: string;
  properties: Record<string, Value>;
  geometry: { lon: number | null; lat: number | null } | null;
  links: ObjectLink[];
}

export interface LineageGraph {
  root: string;
  nodes: { node: string; type: string; id: string | null; release: string | null; title: string; label: string; side: string }[];
  edges: { from: string; to: string; label: string }[];
}

/** Where the links between systems can come from (ADR-0012). */
export interface DependencySource {
  id: string;
  title: string;
  kind: "rules" | "links" | "links and rules" | "model" | "run";
  description: string;
  default: boolean;
  model: string;
  tier: string;
  problem: string | null;
}

export interface DependencyComparison {
  total: { same: number; changed: number; only_a: number; only_b: number };
  other_first_choice: number;
}

export interface FindGroup {
  type: string;
  label: string;
  total: number;
  objects: Brief[];
}

export interface Session {
  clearances: string[];
  clearance: string;
  release: string | null;
  basemap: string;
}

export interface Tileset {
  name: string;
  tier: string;
  zooms: [number, number];
  features: number;
  attribution: string;
}

export class LabError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return (await response.json()) as T;
  let detail = `The lab answered ${response.status}`;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") detail = body.detail;
  } catch {
    // no readable explanation: keep the status
  }
  throw new LabError(detail, response.status);
}

export async function callOp<T>(op: string, payload: unknown, clearance: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v1/ops/${op}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Resilink-Clearance": clearance },
    body: JSON.stringify(payload),
    signal,
  });
  return (await read<{ output: T }>(response)).output;
}

export const getSession = async (): Promise<Session> => read(await fetch("/api/v1/session"));

export const getTilesets = async (release: string, clearance: string): Promise<Tileset[]> =>
  (await read<{ tilesets: Tileset[] }>(await fetch(`/api/v1/tiles/${encodeURIComponent(release)}?clearance=${clearance}`)))
    .tilesets;
