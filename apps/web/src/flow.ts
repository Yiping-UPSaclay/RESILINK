// How a dependency is drawn on the map: a curve from the asset that supports to the one that relies on it, in the
// colour of the first system turning into that of the second, with an arrow at the end. Curved because it is estimated
// (a candidate with a probability); lines that were mapped follow their route. Blue is kept for the selection.
import type { ExpressionSpecification, Map as LibreMap } from "maplibre-gl";
import { NEUTRAL, SYSTEMS } from "./labels";

export type Place = [lon: number, lat: number];

/** How far a curve leaves the straight line, as a share of its length. */
const BEND = 0.16;
const STEPS = 32;
const ARROW = 13; // pixels
/** The radii of the circles around the selected asset and those linked to it, in pixels, with their outline. */
export const RIMS = { selected: 14, linked: 7 };

const toPlane = ([lon, lat]: Place) => ({
  x: (lon + 180) / 360,
  y: 0.5 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / (2 * Math.PI),
});
const toPlace = ({ x, y }: { x: number; y: number }): Place =>
  [x * 360 - 180, (Math.atan(Math.exp((0.5 - y) * 2 * Math.PI)) * 360) / Math.PI - 90];

export const systemColor = (system: string) => SYSTEMS[system]?.color ?? NEUTRAL;
export const systemLabel = (system: string) => SYSTEMS[system]?.label ?? "Other";

/**
 * A link as drawn at one zoom, between the edges of the circles of its two assets (`rims`, their radii in pixels), and
 * the heading of its arrow: degrees clockwise from north, null when the link is too short on screen for one. It always
 * leaves on the left of the way it goes, so that links to nearly aligned assets, or both ways between two assets, stay
 * apart. Null when both are at the same place.
 */
export function flow(from: Place, to: Place, zoom: number, rims: [number, number]): { path: Place[]; heading: number | null } | null {
  const a = toPlane(from), b = toPlane(to);
  const dx = b.x - a.x, dy = b.y - a.y;
  const pixels = Math.hypot(dx, dy) * 512 * 2 ** zoom * 1.07; // the curve is that much longer than the straight line
  if (pixels === 0) return null;
  const c = { x: (a.x + b.x) / 2 + 2 * BEND * dy, y: (a.y + b.y) / 2 - 2 * BEND * dx };
  const plane = (t: number) => ({
    x: (1 - t) ** 2 * a.x + 2 * (1 - t) * t * c.x + t * t * b.x,
    y: (1 - t) ** 2 * a.y + 2 * (1 - t) * t * c.y + t * t * b.y,
  });
  const arrow = pixels - rims[0] - rims[1] > ARROW * 1.5;
  const start = arrow ? rims[0] / pixels : 0;
  const rim = arrow ? 1 - rims[1] / pixels : 1;
  const end = arrow ? rim - (ARROW - 4) / pixels : 1; // under the notch of the arrow
  const tip = plane(rim);
  return {
    path: Array.from({ length: STEPS + 1 }, (_, i) => toPlace(plane(start + ((end - start) * i) / STEPS))),
    heading: arrow ? (Math.atan2(b.x - tip.x, tip.y - b.y) * 180) / Math.PI : null,
  };
}

function arrowImage(color: string): ImageData {
  const size = ARROW * 2 + 4; // drawn at twice the size, with room for its outline
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const g = canvas.getContext("2d")!;
  g.beginPath();
  g.moveTo(size / 2, 3);
  g.lineTo(size - 4, size - 4);
  g.lineTo(size / 2, size - 10);
  g.lineTo(4, size - 4);
  g.closePath();
  g.lineJoin = "round";
  g.lineWidth = 4;
  g.strokeStyle = "#ffffff";
  g.stroke();
  g.fillStyle = color;
  g.fill();
  return g.getImageData(0, 0, size, size);
}

const WIDTH: ExpressionSpecification = ["+", 1.4, ["*", 4.5, ["get", "p"]]];

/** The layers of the links, from the sources `links` (with `lineMetrics`, for the gradient) and `links-ends`. */
export function addFlowLayers(map: LibreMap, before: string) {
  map.addLayer({ id: "flow-edge", type: "line", source: "links", layout: { "line-cap": "round" }, paint: {
    "line-color": "#ffffff", "line-opacity": 0.8, "line-width": ["+", 2.4, WIDTH] } }, before);
  for (const system of [...Object.keys(SYSTEMS), "other"])
    map.addImage(`arrow:${system}`, arrowImage(systemColor(system)), { pixelRatio: 2 });
  map.addLayer({ id: "flow-arrow", type: "symbol", source: "links-ends", layout: {
    "icon-image": ["coalesce", ["image", ["concat", "arrow:", ["get", "to"]]], ["image", "arrow:other"]],
    "icon-anchor": "top", "icon-rotate": ["get", "heading"], "icon-rotation-alignment": "map",
    "icon-offset": ["case", ["get", "chosen"], ["literal", [0, RIMS.selected]], ["literal", [0, RIMS.linked]]],
    "icon-allow-overlap": true, "icon-ignore-placement": true } }, before);
}

/** A gradient cannot depend on the link, so each pair of systems has its layer, added when it is first needed. */
export function addPair(map: LibreMap, from: string, to: string) {
  const id = `flow:${from}:${to}`;
  if (map.getLayer(id)) return;
  map.addLayer({ id, type: "line", source: "links", layout: { "line-cap": "round" },
    filter: ["all", ["==", ["get", "from"], from], ["==", ["get", "to"], to]],
    paint: { "line-width": WIDTH,
      "line-gradient": ["interpolate", ["linear"], ["line-progress"], 0.15, systemColor(from), 0.85, systemColor(to)] } }, "flow-arrow");
}
