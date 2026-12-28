// The map's sources and layers, from the tilesets the lab built for a release (apps/api serves their files).
import type { FilterSpecification, LayerSpecification, StyleSpecification } from "maplibre-gl";
import type { Tileset } from "./api";
import { NEUTRAL, SYSTEMS } from "./labels";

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
  hazard_wildfire: { label: "Past fires (EFFIS)", group: "Hazards", on: false, color: "#5a3c28" },
  wildfire_zones: { label: "Wildfire hazard zones", group: "Hazards", on: false, color: "#e31a1c" },
};

const FLOOD = /^hazard_flood_(.+)$/;
const RETURN = /rp(\d+)(cc)?/;

export function layerOf(t: Tileset): MapLayer {
  const flood = FLOOD.exec(t.name)?.[1];
  if (flood) {
    const years = RETURN.exec(flood);
    const where = flood.includes("_sea_") ? "Sea flood" : flood.includes("_river_") ? "River flood" : "Flood";
    return { id: t.name, group: "Hazards", on: false, color: "#2171b5", minzoom: t.zooms[0],
      label: years ? `${where}, ${Number(years[1]).toLocaleString("en-GB")} years${years[2] ? ", future climate" : ""}` : `Flood ${flood}` };
  }
  const known = NAMES[t.name] ?? { label: t.name, group: "Context" as const, on: false, color: NEUTRAL };
  return { id: t.name, minzoom: t.zooms[0], ...known };
}

const isLine: FilterSpecification = ["==", ["geometry-type"], "LineString"];
const isPoint: FilterSpecification = ["==", ["geometry-type"], "Point"];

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
  if (t.name.startsWith("hazard_flood"))
    return [{ id: `t:${t.name}:fill`, type: "fill", ...at, paint: { "fill-opacity": 0.55, "fill-color": [
      "step", ["coalesce", ["to-number", ["get", "im_max"]], 99], "#9ecae1", 0.51, "#4292c6", 1.01, "#2171b5", 2.01, "#08306b"] } }];
  if (t.name === "hazard_wildfire")
    return [{ id: `t:${t.name}:fill`, type: "fill", ...at, paint: { "fill-color": color, "fill-opacity": 0.5 } }];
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
