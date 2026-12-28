// How floods and past fires are drawn. A flood alone shows its depth; several together show how often each place floods,
// because their depths would hide each other.
import type { ExpressionSpecification } from "maplibre-gl";
import type { Bounds, Positions, Ref, Tileset } from "./api";

/** One blue, from little to much: shallow to deep, rare to frequent. */
export const WATER = {
  light: ["#6baed6", "#3f8fc4", "#1f68a8", "#08306b"],
  dark: ["#2c62a0", "#4a8acb", "#84b4e4", "#cfe2f6"],
};
export const BURNT = { light: "#8a5a3c", dark: "#e0a878" };

export const DEPTHS = ["Up to 0.5 m", "Up to 1 m", "Up to 2 m", "May exceed 2 m"];
export const OFTEN = ["Once in 1,000 years", "Once in 100 years, future climate", "Once in 100 years", "Once in 10 years"];

export const FIRES = "hazard_wildfire"; // the tileset with one shape per past fire
const FLOOD = /^hazard_flood_(.+)$/;
const YEARS = /rp(\d+)(cc)?/;

export interface FloodMap {
  scenario: string;
  sea: boolean | null;
  years: number | null;
  future: boolean;
  often: number; // its place in OFTEN
}

/** What a tileset's name says of the flood it draws; null for the others. */
export function floodOf(tileset: string): FloodMap | null {
  const scenario = FLOOD.exec(tileset)?.[1];
  if (!scenario) return null;
  const said = YEARS.exec(scenario);
  const years = said ? Number(said[1]) : null, future = !!said?.[2];
  return {
    scenario, years, future,
    sea: scenario.includes("_sea_") ? true : scenario.includes("_river_") ? false : null,
    often: years === null || years > 300 ? 0 : future ? 1 : years > 30 ? 2 : 3,
  };
}

export interface HazardsShown {
  floods: string[]; // tilesets
  fires: string[]; // scenarios
}

/** The hazards to draw by themselves: those listed when hazards are explored, and the selected one. A selected flood
 * takes the place of the others. While results are shown, floods wait: two coloured surfaces cannot be read together. */
export function hazardsShown(tilesets: Tileset[], set: Positions | undefined, selected: Ref | null, results: boolean): HazardsShown {
  const drawable = new Map(tilesets.flatMap((t) => {
    const flood = floodOf(t.name);
    return flood ? [[flood.scenario, t.name] as const] : [];
  }));
  const listed = set?.type === "hazard_scenario" ? set.ids : [];
  const chosen = selected?.type === "hazard_scenario" ? selected.id : "";
  const mine = drawable.get(chosen);
  return {
    floods: results ? [] : mine ? [mine] : listed.flatMap((id) => drawable.get(id) ?? []),
    fires: tilesets.some((t) => t.name === FIRES) ? [...new Set([...listed, ...(chosen ? [chosen] : [])])].filter((id) => !drawable.has(id)) : [],
  };
}

export const depth = (dark: boolean): ExpressionSpecification => {
  const [a, b, c, d] = WATER[dark ? "dark" : "light"] as [string, string, string, string];
  return ["step", ["coalesce", ["to-number", ["get", "im_max"]], 99], a, 0.51, b, 1.01, c, 2.01, d];
};
export const often = (flood: FloodMap, dark: boolean): string => WATER[dark ? "dark" : "light"][flood.often]!;

/** The width of an extent on screen, in pixels. */
export const across = ([west, , east]: Bounds, zoom: number): number => ((east - west) / 360) * 512 * 2 ** zoom;
