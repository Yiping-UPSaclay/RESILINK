// The map's sources and layers, from the tilesets the lab built for a release (apps/api serves their files).
import type { FilterSpecification, LayerSpecification, StyleSpecification } from "maplibre-gl";
import type { Tileset } from "./api";
import { BURNT, depth, floodOf } from "./hazards";
import { HAZARDS, NEUTRAL, SYSTEMS } from "./labels";

export type Basemap = "plan" | "photo" | "none";

const wmts = (server: string, layer: string, format: string) =>
  `${server}/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=${layer}&STYLE=normal&FORMAT=${format}` +
  "&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}";

export function baseStyle(server: string): StyleSpecification {
  const ign = '<a href="https://geoservices.ign.fr" target="_blank" rel="noreferrer">IGN Géoplateforme</a>';
  return {
    version: 8,
    sources: {
      plan: { type: "raster", tileSize: 256, maxzoom: 19, attribution: ign,
        tiles: [wmts(server, "GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png")] },
      photo: { type: "raster", tileSize: 256, maxzoom: 19, attribution: ign,
        tiles: [wmts(server, "ORTHOIMAGERY.ORTHOPHOTOS", "image/jpeg")] },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#edeff2" } },
      { id: "plan", type: "raster", source: "plan", paint: { "raster-saturation": -0.85, "raster-opacity": 0.75 } },
      { id: "photo", type: "raster", source: "photo", layout: { visibility: "none" } },
    ],
  };
}

/** Dark theme: the same plan with its colours turned round, dimmed. */
export const planPaint = (dark: boolean) =>
  dark
    ? { "raster-saturation": -1, "raster-brightness-min": 0.85, "raster-brightness-max": 0.08, "raster-opacity": 0.8 }
    : { "raster-saturation": -0.85, "raster-brightness-min": 0, "raster-brightness-max": 1, "raster-opacity": 0.75 };

export interface MapLayer {
  id: string; // the tileset, or the family of tilesets switched together
  label: string;
  group: "Networks" | "Hazards" | "Context";
  on: boolean;
  color: string;
  minzoom: number;
}

const NAMES: Record<string, Omit<MapLayer, "id" | "minzoom">> = {
  admin: { label: "Communes", group: "Context", on: true, color: "#8f99a8" },
  elec_hv: { label: "Electricity, high voltage", group: "Networks", on: true, color: SYSTEMS.elec!.color },
  elec_mv: { label: "Electricity, medium voltage", group: "Networks", on: true, color: SYSTEMS.elec!.color },
  elec_mvlv: { label: "MV/LV substations", group: "Networks", on: true, color: SYSTEMS.elec!.color },
  gas_tx: { label: "Gas transmission", group: "Networks", on: true, color: SYSTEMS.gas!.color },
  telecom: { label: "Mobile sites and exchanges", group: "Networks", on: true, color: SYSTEMS.telecom!.color },
  hazard_wildfire: { label: "Past fires (EFFIS)", group: "Hazards", on: false, color: BURNT.light },
  wildfire_zones: { label: "Wildfire hazard zones", group: "Hazards", on: false, color: "#e31a1c" },
};

export function layerOf(t: Tileset): MapLayer {
  const flood = floodOf(t.name);
  if (flood) {
    const where = flood.sea === null ? "Flood" : flood.sea ? "Sea flood" : "River flood";
    return { id: t.name, group: "Hazards", on: false, color: HAZARDS.flood!.color, minzoom: t.zooms[0],
      label: flood.years ? `${where}, ${flood.years.toLocaleString("en-GB")} years${flood.future ? ", future climate" : ""}` : `Flood ${flood.scenario}` };
  }
  const known = NAMES[t.name] ?? { label: t.name, group: "Context" as const, on: false, color: NEUTRAL };
  return { id: t.name, minzoom: t.zooms[0], ...known };
}

const isLine: FilterSpecification = ["==", ["geometry-type"], "LineString"];
const isPoint: FilterSpecification = ["==", ["geometry-type"], "Point"];

/** Which tileset lies over which: zones, then floods from the rarest to the most frequent, fires, limits, networks. */
export function height(name: string): number {
  const flood = floodOf(name);
  if (flood) return 1 + flood.often / 10;
  return name === "wildfire_zones" ? 0 : name.startsWith("hazard") ? 2 : name === "admin" ? 3 : 4;
}

/** The drawing layers of one tileset. Ids start with "t:" so clicks and hovers know them. */
export function drawingLayers(t: Tileset): LayerSpecification[] {
  const { color } = layerOf(t);
  const at = { source: `t:${t.name}`, "source-layer": t.name };
  if (t.name === "admin")
    return [{ id: "t:admin:line", type: "line", ...at, filter: ["==", ["get", "level"], "commune"],
      paint: { "line-color": color, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 0.3, 13, 1.2], "line-opacity": 0.6 } }];
  if (t.name === "wildfire_zones")
    return [{ id: `t:${t.name}:fill`, type: "fill", ...at, paint: { "fill-opacity": 0.45, "fill-color": [
      "match", ["get", "class_code"], 1, "#fff5cc", 2, "#fed976", 3, "#fd8d3c", 4, "#e31a1c", 5, "#b10026", "#67004d"] } }];
  if (floodOf(t.name))
    return [{ id: `t:${t.name}:fill`, type: "fill", ...at, paint: { "fill-opacity": 0.65, "fill-antialias": false, "fill-color": depth(false) } }];
  if (t.name === "hazard_wildfire")
    return [{ id: `t:${t.name}:fill`, type: "fill", ...at, paint: { "fill-color": color, "fill-opacity": 0.55 } }];
  const big = t.name === "elec_hv" || t.name === "gas_tx";
  const line = big ? 0.9 : 0.6, dot = 0.85; // also kept as metadata: the networks fade while results are shown
  return [
    { id: `t:${t.name}:line`, type: "line", ...at, filter: isLine, layout: { "line-cap": "round" }, metadata: { opacity: line }, paint: {
      "line-color": color, "line-opacity": line,
      "line-width": big ? ["interpolate", ["linear"], ["zoom"], 7, 1, 13, 3] : ["interpolate", ["linear"], ["zoom"], 10, 0.4, 15, 2] } },
    { id: `t:${t.name}:point`, type: "circle", ...at, filter: isPoint, metadata: { opacity: dot }, paint: {
      "circle-color": color, "circle-opacity": dot, "circle-stroke-color": "#ffffff", "circle-stroke-width": big ? 1 : 0.5,
      "circle-radius": big ? ["interpolate", ["linear"], ["zoom"], 7, 2.5, 13, 7] : ["interpolate", ["linear"], ["zoom"], 10, 1.6, 15, 5] } },
  ];
}
