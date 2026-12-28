// How results are written and coloured. The numbers and the class limits come from the lab (experiments.* operations).
import type { ExpressionSpecification } from "maplibre-gl";
import type { Band, Measure, Run } from "./api";

/** One hue, the runs' violet, from little to much. Blue means selected and floods; orange and pink are systems. */
export const RAMP = {
  light: ["#baabf2", "#9c87ea", "#7f66df", "#6447c9", "#4a2fa3", "#301a74"],
  dark: ["#5746aa", "#6c5bc4", "#8573da", "#a092ea", "#bdb2f3", "#ded8fc"],
};

export const OPACITY = 0.72; // on the map; the legend shows the same

const HAZARDS: Record<string, string> = { flood: "Floods", wildfire: "Wildfires" };

const day = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";
export const runTitle = (r: Pick<Run, "hazards" | "experiment">) =>
  r.hazards.map((h) => HAZARDS[h] ?? h).join(" and ") || r.experiment;
export const runDate = (r: { created: string | null }) => day(r.created);

/** Whether a title has all these words, in any order, accents and thousands commas aside: '100' is not '1,000'. */
export function named(title: string, words: string): boolean {
  const plain = (t: string) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
  const has = plain(title), whole = has.replaceAll(",", "").split(" ");
  return plain(words).split(/\s+/).filter(Boolean).every((w) => has.includes(w) || whole.includes(w));
}

/** Two or three figures: more would claim a precision a simulation does not have. */
export function rounded(value: number): string {
  if (value === 0) return "0";
  if (value < 0.001) return "<0.001";
  if (value >= 999_500) return `${(value / 1e6).toLocaleString("en-GB", { maximumSignificantDigits: 3 })} million`;
  return value.toLocaleString("en-GB", { maximumSignificantDigits: value >= 100 ? 3 : 2 });
}

/** Hours as people say them: 34 h, 25 min, under a minute. */
export function duration(hours: number): string {
  if (hours === 0) return "0";
  if (hours * 60 < 0.95) return "<1 min";
  return hours < 0.995 ? `${Math.round(hours * 60)} min` : `${rounded(hours)} h`;
}

export function measured(measure: Pick<Measure, "id">, value: number | null | undefined): string {
  if (value === null || value === undefined) return "–";
  if (measure.id === "p_disruption") return value > 0 && value < 0.01 ? "<1%" : `${Math.round(value * 100)}%`;
  return measure.id === "mean_outage_h" ? duration(value) : rounded(value);
}

export function range(b: Band | undefined): string {
  if (!b || b.p05 === null || b.p95 === null) return "";
  const [low, high] = [rounded(b.p05), rounded(b.p95)];
  const millions = low.endsWith(" million") && high.endsWith(" million");
  return `${millions ? low.replace(" million", "") : low} to ${high}`;
}

/** The classes of a legend: from the first limit down to the last one up. */
export function classes(m: Measure): string[] {
  const at = (v: number) => (m.id === "p_disruption" ? `${Math.round(v * 100)}%` : m.id === "mean_outage_h" ? duration(v) : v.toLocaleString("en-GB"));
  const between = (a: string, b: string) => {
    const [, unit] = /(%| \D+)$/.exec(b) ?? [];
    return `${unit && a.endsWith(unit) ? a.slice(0, -unit.length) : a} to ${b}`; // '1 to 6 h', but '10 min to 1 h'
  };
  const limits = m.breaks.map(at);
  return [`under ${limits[0]}`, ...limits.slice(1).map((b, i) => between(limits[i]!, b)), `${limits.at(-1)} or more`];
}

export const fill = (m: Measure, dark: boolean): ExpressionSpecification => {
  const ramp = RAMP[dark ? "dark" : "light"];
  return ["step", ["to-number", ["get", m.id]], ramp[0]!, ...m.breaks.flatMap((b, i) => [b, ramp[i + 1]!])] as unknown as ExpressionSpecification;
};
