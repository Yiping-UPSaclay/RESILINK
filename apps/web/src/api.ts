// The lab's operations over HTTP (apps/api): those that read, and what a person may add (ADR-0015). The workspace has no
// other access to data.
import type * as GeoJSON from "geojson";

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

export type Bounds = [west: number, south: number, east: number, north: number];

export interface Positions {
  type: string;
  total: number;
  shown: number;
  bounds: Bounds | null;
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
  geometry: { lon: number | null; lat: number | null; bounds?: Bounds } | null; // bounds: what the lab knows the shape of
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

/** A run of the lab, and what it says about places (ADR-0013). */
export interface Run {
  run_id: string;
  experiment: string;
  release: string;
  created: string | null;
  hazards: string[];
  scenarios: number;
  worlds: number | null;
  maturity: string | null;
  plan: boolean; // simulated with the plan of a study
}

export interface Band {
  value: number;
  p05: number | null;
  p95: number | null;
}

export interface Scenario {
  scenario_id: string;
  title: string;
  hazard: string | null;
  event: boolean; // a past event, rather than a return period
  return_period_y: number | null;
  annual_rate: number | null;
  area_ha: number | null;
  loss: Record<string, Band>;
}

export type MeasureId = "p_disruption" | "mean_outage_h" | "people_hours" | "avoided_h" | "avoided_people_hours";

export interface Measure {
  id: MeasureId;
  label: string;
  unit: string;
  breaks: number[];
}

export interface RunScenarios {
  run_id: string;
  release: string;
  experiment: string;
  maturity: string | null;
  finished_at: string | null;
  worlds: number | null;
  systems: string[];
  unit: string;
  disruption_h: number;
  costliest: string;
  scenarios: Scenario[];
  year: Record<string, Band> | null;
  measures: { scenario: Measure[]; year: Measure[] };
  plan: { actions: number; study?: string } | null;
  avoided: Record<string, Record<string, Band>> | null; // what the plan avoids, by scenario then system
  levels: Level[]; // how finely the results may be seen
}

export type Level = "commune" | "cell";

export type PlaceResult = { id: string; commune: string; name: string; people: number } & Record<MeasureId, number | null>;

export interface PlaceResults {
  affected: number;
  total_people_hours: number;
  places: PlaceResult[];
}

export interface ResultsMap {
  affected: number;
  bounds: [number, number, number, number] | null;
  features: GeoJSON.FeatureCollection;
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

/** A long computation asked from the pages: it runs in the lab, whatever page is open. */
export interface Job {
  job_id: string;
  op: string;
  study_id: string;
  state: "running" | "done" | "failed" | "stopped";
  step: string;
  problem: string;
  output: { answer_id?: string } | null;
  elapsed_s: number;
}

export const fetchJobs = async (): Promise<Job[]> => (await read<{ jobs: Job[] }>(await fetch("/api/v1/jobs"))).jobs;

export const startJob = async (op: string, payload: unknown, clearance: string): Promise<Job> =>
  read(await fetch(`/api/v1/jobs/${op}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Resilink-Clearance": clearance },
    body: JSON.stringify(payload),
  }));

export const stopJob = async (id: string): Promise<Job> => read(await fetch(`/api/v1/jobs/${id}/stop`, { method: "POST" }));

export const getSession = async (): Promise<Session> => read(await fetch("/api/v1/session"));

export const getTilesets = async (release: string, clearance: string): Promise<Tileset[]> =>
  (await read<{ tilesets: Tileset[] }>(await fetch(`/api/v1/tiles/${encodeURIComponent(release)}?clearance=${clearance}`)))
    .tilesets;
