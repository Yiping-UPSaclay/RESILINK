// How things are named and coloured on screen. Colours are those of the Streamlit lab (apps/streamlit/lib/style.py):
// Okabe-Ito, colour-blind safe.
import type { IconName } from "@blueprintjs/icons";
import type { Ontology, Value } from "./api";
import { BURNT } from "./hazards";

export const SYSTEMS: Record<string, { label: string; color: string }> = {
  elec: { label: "Electricity", color: "#e69f00" },
  gas: { label: "Gas", color: "#0072b2" },
  telecom: { label: "Mobile telecom", color: "#cc79a7" },
  facility: { label: "Facilities", color: "#787878" },
};
export const NEUTRAL = "#738091";

export const HAZARDS: Record<string, { label: string; plural: string; color: string }> = {
  flood: { label: "Flood", plural: "Floods", color: "#2171b5" },
  wildfire: { label: "Wildfire", plural: "Wildfires", color: BURNT.light },
};
/** The colour of an object: that of its system or its hazard. */
export const colorOf = (group: unknown, otherwise = NEUTRAL): string =>
  SYSTEMS[String(group)]?.color ?? HAZARDS[String(group)]?.color ?? otherwise;

export type Family = "infrastructure" | "analyse" | "knowledge" | "data";

/** `inside`: not in the left bar; found through a study or a method, and by searching. */
export const TYPES: Record<string, { icon: IconName; plural: string; family: Family; color: string; inside?: boolean }> = {
  asset: { icon: "office", plural: "Assets", family: "infrastructure", color: NEUTRAL },
  line: { icon: "flow-linear", plural: "Lines", family: "infrastructure", color: NEUTRAL },
  commune: { icon: "map", plural: "Communes", family: "infrastructure", color: "#5f6b7c" },
  hazard_scenario: { icon: "warning-sign", plural: "Hazards", family: "infrastructure", color: "#2171b5" },
  study: { icon: "comparison", plural: "Studies", family: "analyse", color: "#7961db" },
  method: { icon: "wrench", plural: "Methods", family: "analyse", color: "#00998c" },
  question: { icon: "help", plural: "Questions", family: "analyse", color: "#5f6b7c", inside: true },
  result: { icon: "timeline-bar-chart", plural: "Results", family: "analyse", color: "#7961db", inside: true },
  run: { icon: "play", plural: "Runs", family: "analyse", color: "#7961db", inside: true },
  benchmark_score: { icon: "endorsed", plural: "Scores", family: "analyse", color: "#00998c", inside: true },
  paper: { icon: "manual", plural: "Papers", family: "knowledge", color: "#1c6e42" },
  release: { icon: "box", plural: "Releases", family: "data", color: "#9881f3" },
  source: { icon: "database", plural: "Sources", family: "data", color: "#147eb3" },
  rule: { icon: "function", plural: "Rules", family: "knowledge", color: "#b04fb0" },
  dependency_source: { icon: "flow-branch", plural: "Link sources", family: "knowledge", color: "#d13913" },
  assumption: { icon: "help", plural: "Assumptions", family: "knowledge", color: "#946638" },
  evidence: { icon: "citation", plural: "Evidence", family: "knowledge", color: "#29a634" },
  document: { icon: "document", plural: "Documents", family: "knowledge", color: "#1c6e42" },
  proposal: { icon: "inbox", plural: "Proposals", family: "knowledge", color: "#db2c6f" },
};

export const typeInfo = (type: string) =>
  TYPES[type] ?? { icon: "cube" as IconName, plural: type, family: "data" as Family, color: NEUTRAL, inside: false };

const PROPERTY_LABELS: Record<string, string> = {
  layer: "System",
  population: "Inhabitants",
  census_date: "Counted on",
  area_km2: "Area",
  commune_code: "Commune code",
  code: "INSEE code",
  class: "Kind",
  voltage_kv: "Voltage",
  is_source: "Supply source",
  in_core: "In the study area",
  primary_source: "Data source",
  pos_uncertainty_m: "Position accuracy",
  length_m: "Length",
  aerial_share: "Overhead share",
  src_rid: "From",
  dst_rid: "To",
  return_period_y: "Return period",
  annual_rate: "Yearly rate",
  set_id: "Hazard map",
  set_kind: "Kind of event",
  season: "Year",
  im_type: "What it gives",
  generator: "Prepared by",
  fire_start: "Started",
  fire_end: "Ended",
  area_ha: "Burnt area",
  elapsed_s: "Computing time",
  distance_m: "Distance",
  rule_id: "Rule",
  p: "Link probability",
  qa_status: "Quality checks",
  sources_count: "Number of sources",
  outputs_tier: "Results clearance",
  docs_url: "Documentation",
  doc_id: "Document",
  problem: "Cannot be used",
  rule_ids: "Rules used",
  way: "In the lab",
  gives: "Gives",
  when: "When",
  step: "Planned for step",
  read: "Read so far",
  short: "Cited as",
  doi_url: "Publisher's page",
  hal_url: "Open version",

};

/** Codes of the lab's hazard tables, as people say them. */
const VALUE_LABELS: Record<string, Record<string, string>> = {
  hazard: Object.fromEntries(Object.entries(HAZARDS).map(([k, v]) => [k, v.label])),
  set_id: {
    tri2020_river: "River floods (TRI 2020)", tri2020_river_cc: "River floods, future climate",
    tri2020_sea: "Sea floods (TRI 2020)", tri2020_sea_cc: "Sea floods, future climate",
    effis_burnt_areas: "Past fires (EFFIS)",
  },
  set_kind: { return_periods: "By return period", event_catalogue: "Past event" },
  origin: { lab: "Kept with the lab", "this computer": "Added on this computer", runs: "Runs that no study asked for", problem: "Cannot be read" },
  way: { simulation: "The lab's simulation", reference: "Reference", installed: "Runs in the lab", "by file": "By file", planned: "Planned" },
  im_type: { depth_m: "Water depth", burnt: "Burnt area" },
};
/** Codes that a link of the object already shows, or its own title: left out of its properties. */
export const CODES = new Set(["title", "text", "question_id", "question_ids", "study_id", "method_id", "paper_id", "assumption_ids", "run_id", "brings"]);
/** Filters whose values have an order of their own, the latest first; the others go by number of objects. */
export const LATEST_FIRST = new Set(["season"]);

export function propertyLabel(name: string): string {
  const known = PROPERTY_LABELS[name];
  if (known) return known;
  const text = name.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Properties in the order the ontology gives them: what matters first. */
export function inOrder(properties: Record<string, Value>, onto: Ontology | undefined, type: string): [string, Value][] {
  const order = onto?.types.find((t) => t.id === type)?.properties ?? [];
  const at = (k: string) => (order.includes(k) ? order.indexOf(k) : order.length);
  return Object.entries(properties).sort(([a], [b]) => at(a) - at(b));
}

const number = (v: number, digits = 0) => v.toLocaleString("en-GB", { maximumFractionDigits: digits });

export function percent(p: number): string {
  return p > 0 && p < 0.01 ? "<1%" : `${Math.round(p * 100)}%`;
}

/** A property's value as people read it. Empty for a missing value. */
export function formatValue(name: string, value: Value | undefined, classLabels: Record<string, string> = {}): string {
  if (value === null || value === undefined || value === "") return "";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "boolean" || value === "True" || value === "False")
    return value === true || value === "True" ? "Yes" : "No";
  if (VALUE_LABELS[name]) return VALUE_LABELS[name][String(value)] ?? String(value).replaceAll("_", " ");
  if (name === "season" || name === "year") return String(value);
  if (name === "layer") return SYSTEMS[String(value)]?.label ?? String(value);
  if (name === "class") return classLabels[String(value)] ?? String(value).replaceAll("_", " ");
  if (typeof value === "number") {
    if (name === "voltage_kv") return `${number(value, 1)} kV`;
    if (name === "return_period_y") return `${number(value)} years`;
    if (name === "area_ha") return `${number(value)} ha`;
    if (name === "area_km2") return `${number(value, 1)} km²`;
    if (name === "p" || name === "aerial_share" || name === "confidence") return percent(value);
    if (name === "elapsed_s") return value >= 120 ? `${number(value / 60)} min` : `${number(value)} s`;
    if (name.endsWith("_m")) return value >= 1000 ? `${number(value / 1000, 1)} km` : `${number(value)} m`;
    return number(value, 4);
  }
  if (/^\d{4}-\d{2}-\d{2}[T ]\d{2}:/.test(value))
    return new Date(value).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
  return name === "status" || name === "maturity" ? value.replaceAll("_", " ") : value;
}
