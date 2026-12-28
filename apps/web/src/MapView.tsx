import { Button, Checkbox, Classes, Icon, PopoverNext, Radio, RadioGroup, Tag } from "@blueprintjs/core";
import {
  addProtocol, AttributionControl, LngLatBounds, Map as LibreMap, NavigationControl, ScaleControl, setWorkerUrl,
  type GeoJSONSource, type LngLatBoundsLike, type MapGeoJSONFeature,
} from "maplibre-gl";
import type * as GeoJSON from "geojson";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import { Protocol } from "pmtiles";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Ref } from "./api";
import { addFlowLayers, addPair, flow, RIMS, systemColor, systemLabel, type Place } from "./flow";
import { useSourceInUse } from "./LinksFrom";
import { formatValue, inOrder, propertyLabel, SYSTEMS, typeInfo } from "./labels";
import { baseStyle, drawingLayers, layerOf, planPaint, type Basemap } from "./mapStyle";
import { useLinked, useObject, useOntology, usePositions, useTilesets } from "./queries";
import { refKey, sameRef, useWorkspace } from "./store";

setWorkerUrl(workerUrl); // built with the pages, so it comes from this server
addProtocol("pmtiles", new Protocol().tile);

type Feature = GeoJSON.Feature<GeoJSON.Point | GeoJSON.LineString>;
const none: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
const collection = (features: Feature[]): GeoJSON.FeatureCollection => ({ type: "FeatureCollection", features });
const point = (lon: number, lat: number, properties: Record<string, unknown> = {}): Feature => ({
  type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties,
});
const setData = (map: LibreMap, source: string, data: GeoJSON.FeatureCollection) =>
  (map.getSource(source) as GeoJSONSource | undefined)?.setData(data);

/** The object a drawn feature stands for. */
function refOf(f: MapGeoJSONFeature, release: string): Ref | null {
  const p = f.properties;
  if (f.source === "set" || f.source === "linked") return { type: String(p.type), id: String(p.id), release };
  if (p.rid) return { type: f.geometry.type.endsWith("LineString") ? "line" : "asset", id: String(p.rid), release };
  if (p.scenario_id) return { type: "hazard_scenario", id: String(p.scenario_id), release };
  return null;
}

function HoverCard({ at, target, quick }: { at: { x: number; y: number }; target: Ref; quick: string }) {
  const [settled, setSettled] = useState<Ref | null>(null);
  useEffect(() => {
    const t = setTimeout(() => setSettled(target), 120); // look up once the pointer rests
    return () => clearTimeout(t);
  }, [target]);
  const { data } = useObject(sameRef(settled, target) ? settled : null);
  const { data: onto } = useOntology();
  const card = useRef<HTMLDivElement>(null);
  const [side, setSide] = useState({ left: false, up: false });
  useEffect(() => {
    const box = card.current?.parentElement?.getBoundingClientRect();
    const own = card.current?.getBoundingClientRect();
    if (box && own) setSide({ left: at.x + own.width + 24 > box.width, up: at.y + own.height + 24 > box.height });
  }, [at.x, at.y, data]);
  const rows = data
    ? inOrder(data.properties, onto, data.type).filter(([k]) => !["name", "in_core", "confidence", "src_rid", "dst_rid"].includes(k))
        .map(([k, v]) => [k, formatValue(k, v, onto?.class_labels)] as const).filter(([, v]) => v).slice(0, 7)
    : [];
  const links = data?.links.filter((l) => l.count && l.link === "relies_on") ?? [];
  return (
    <div ref={card} className={`hover-card ${Classes.ELEVATION_2}`} role="status"
      style={{ transform: `translate(${at.x + (side.left ? -14 : 14)}px, ${at.y + (side.up ? -14 : 14)}px) translate(${side.left ? "-100%" : "0"}, ${side.up ? "-100%" : "0"})` }}>
      <strong>{data?.title ?? quick}</strong>
      <span className="quiet">{data?.label ?? " "}</span>
      <dl>
        {rows.map(([k, v]) => (
          <div key={k}><dt>{propertyLabel(k)}</dt><dd>{v}</dd></div>
        ))}
      </dl>
      {links.length > 0 && (
        <div className="card-links">
          {links.map((l) => <Tag key={`${l.link}${l.direction}`} minimal>{l.label} {l.count?.toLocaleString("en-GB")}</Tag>)}
        </div>
      )}
      <span className="quiet">Click to open</span>
    </div>
  );
}

function FlowSample({ from, to }: { from: string; to: string }) {
  const id = `flow-${from}-${to}`;
  return (
    <svg width="54" height="16" viewBox="0 0 54 16" aria-hidden>
      <defs>
        <linearGradient id={id} gradientUnits="userSpaceOnUse" x1="2" x2="44" y1="0" y2="0">
          <stop offset="0.15" stopColor={systemColor(from)} />
          <stop offset="0.85" stopColor={systemColor(to)} />
        </linearGradient>
      </defs>
      <path d="M2 13 Q22 0 44 9" fill="none" stroke={`url(#${id})`} strokeWidth="2.6" />
      <path d="M52 12.5 L42 13.5 L44.5 9 L45 3.5 Z" fill={systemColor(to)} />
    </svg>
  );
}

export function MapView({ basemap }: { basemap: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<LibreMap | null>(null);
  const [zoom, setZoom] = useState(8);
  const [base, setBase] = useState<Basemap>("plan");
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [over, setOver] = useState<{ x: number; y: number; ref: Ref; quick: string } | null>(null);
  const { release, type, query, filters, selected, hovered, dark, view } = useWorkspace();
  const { data: onto } = useOntology();
  const { data: tilesets } = useTilesets();
  const { data: set } = usePositions();
  const { data: obj } = useObject(selected);
  const isAsset = selected?.type === "asset";
  const reliesOn = useLinked(selected, "relies_on", "forward", isAsset);
  const supports = useLinked(selected, "relies_on", "reverse", isAsset);
  const geographic = onto?.types.find((t) => t.id === type)?.geometry ?? false;
  const layers = useMemo(() => (tilesets ?? []).map(layerOf), [tilesets]);
  const isOn = (id: string, on: boolean) => chosen[id] ?? on;

  useEffect(() => {
    if (!box.current) return;
    const m = new LibreMap({
      container: box.current, style: baseStyle(basemap), center: [5.05, 43.52], zoom: 8.4, attributionControl: false,
      dragRotate: false, pitchWithRotate: false,
    });
    m.addControl(new NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new ScaleControl({ unit: "metric" }), "bottom-left");
    m.addControl(new AttributionControl({ compact: true }), "bottom-right");
    m.on("zoomend", () => setZoom(m.getZoom()));
    m.on("zoom", () => setZoom((now) => (Math.abs(m.getZoom() - now) > 0.5 ? m.getZoom() : now))); // the links keep to the edges of the circles
    m.on("load", () => {
      for (const id of ["set", "links-ends", "linked", "hovered", "selected"]) m.addSource(id, { type: "geojson", data: none });
      m.addSource("links", { type: "geojson", data: none, lineMetrics: true }); // measured, for the gradient
      const systems = ["match", ["get", "group"], ...Object.entries(SYSTEMS).flatMap(([k, v]) => [k, v.color]), "#738091"];
      m.addLayer({ id: "set", type: "circle", source: "set", paint: {
        "circle-color": systems as never, "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.2,
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 7, 3, 12, 5.5, 16, 8] } });
      m.addLayer({ id: "linked", type: "circle", source: "linked", paint: {
        "circle-color": systems as never, "circle-radius": 6, "circle-stroke-color": "#1c2127", "circle-stroke-width": 1.8 } });
      addFlowLayers(m, "linked");
      m.addLayer({ id: "hovered", type: "circle", source: "hovered", paint: {
        "circle-color": "#2d72d2", "circle-opacity": 0.18, "circle-radius": 14, "circle-stroke-color": "#2d72d2", "circle-stroke-width": 1.5 } });
      m.addLayer({ id: "selected", type: "circle", source: "selected", paint: {
        "circle-color": "#2d72d2", "circle-opacity": 0.15, "circle-radius": 13, "circle-stroke-color": "#2d72d2", "circle-stroke-width": 3 } });
      setMap(m);
    });
    // the sources stay one click away once read
    const fold = setTimeout(() => m.getContainer().querySelector(".maplibregl-ctrl-attrib")?.classList.remove("maplibregl-compact-show"), 8000);
    return () => {
      clearTimeout(fold);
      setMap(null);
      m.remove();
    };
  }, [basemap]);

  // the release's networks and hazards, under the explored set
  useEffect(() => {
    if (!map || !tilesets) return;
    const clearance = useWorkspace.getState().clearance;
    const depth = (n: string) => (/^(hazard|wildfire)/.test(n) ? 0 : n === "admin" ? 1 : 2);
    for (const t of [...tilesets].sort((a, b) => depth(a.name) - depth(b.name))) {
      map.addSource(`t:${t.name}`, {
        type: "vector", attribution: t.attribution,
        url: `pmtiles://${location.origin}/tiles/${encodeURIComponent(release)}/${encodeURIComponent(t.name)}.pmtiles?clearance=${clearance}`,
      });
      for (const l of drawingLayers(t))
        map.addLayer({ ...l, layout: { ...l.layout, visibility: layerOf(t).on ? "visible" : "none" } } as typeof l, "set");
    }
    return () => {
      if (!map.style) return; // the map itself is gone
      for (const l of map.getStyle().layers) if (l.id.startsWith("t:")) map.removeLayer(l.id);
      for (const s of Object.keys(map.getStyle().sources)) if (s.startsWith("t:")) map.removeSource(s);
    };
  }, [map, tilesets, release]);

  useEffect(() => {
    if (!map) return;
    for (const l of layers)
      for (const part of ["line", "point", "fill"]) {
        const id = `t:${l.id}:${part}`;
        if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", isOn(l.id, l.on) ? "visible" : "none");
      }
  }); // after every change: tilesets, choices

  useEffect(() => {
    if (!map) return;
    map.setLayoutProperty("plan", "visibility", base === "plan" ? "visible" : "none");
    map.setLayoutProperty("photo", "visibility", base === "photo" ? "visible" : "none");
    map.setPaintProperty("background", "background-color", dark ? "#1c2127" : "#edeff2");
    map.setPaintProperty("flow-edge", "line-color", dark && base !== "photo" ? "#111418" : "#ffffff");
    map.setPaintProperty("linked", "circle-stroke-color", dark || base === "photo" ? "#ffffff" : "#1c2127");
    for (const [k, v] of Object.entries(planPaint(dark))) map.setPaintProperty("plan", k as "raster-opacity", v);
  }, [map, base, dark]);

  // the explored set; the map moves to it when the words or filters change
  const framed = useRef("");
  useEffect(() => {
    if (!map) return;
    if (!geographic || !set) return void setData(map, "set", none);
    const narrowed = query !== "" || Object.keys(filters).length > 0;
    const everything = !narrowed && (tilesets?.length ?? 0) > 0; // the networks below already show all of it
    setData(map, "set", everything ? none : collection(set.ids.map((id, i) =>
      point(set.lon[i]!, set.lat[i]!, { id, type, title: set.titles[i], group: set.groups[i] }))));
    const key = JSON.stringify([release, type, query, filters]);
    if (framed.current === key || !set.bounds) return;
    const first = framed.current === "";
    framed.current = key;
    if (first && useWorkspace.getState().selected) return;
    const [west, south, east, north] = set.bounds;
    const bounds: LngLatBoundsLike = [[west, south], [east, north]];
    map.fitBounds(bounds, { padding: 50, maxZoom: 14, duration: first ? 0 : 600 });
  }, [map, set, geographic, tilesets, type, query, filters, release]);

  // the selected object, and what it relies on or supports
  const here = obj && sameRef(obj, selected) && obj.geometry?.lon != null && obj.geometry.lat != null
    ? ([obj.geometry.lon, obj.geometry.lat] as [number, number]) : null;
  const lon = here?.[0], lat = here?.[1];
  const system = String(obj?.properties.layer ?? "other");
  const flows = useMemo(() => {
    if (!isAsset || lon == null || lat == null) return [];
    const drawn = (found: typeof reliesOn.data, supporting: boolean) => (found?.objects ?? []).flatMap((o) => {
      if (o.lon == null || o.lat == null) return [];
      const other = String(o.summary.layer ?? "other");
      const [from, to] = supporting ? [other, system] : [system, other]; // the way the service goes, and a failure
      return [{ object: o, supporting, from, to, at: [o.lon, o.lat] as Place }];
    });
    return [...drawn(reliesOn.data, true), ...drawn(supports.data, false)];
  }, [isAsset, lon, lat, system, reliesOn.data, supports.data]);
  const pairs = [...new Map(flows.map((f) => [`${f.from}>${f.to}`, f])).values()];
  useEffect(() => {
    if (!map) return;
    setData(map, "selected", lon != null && lat != null ? collection([point(lon, lat)]) : none);
    setData(map, "linked", collection(flows.map(({ object: o, at }) => point(...at, { id: o.id, type: o.type, title: o.title, group: o.summary.layer }))));
  }, [map, lon, lat, flows]);
  useEffect(() => {
    if (!map) return;
    const curves: Feature[] = [], ends: Feature[] = [];
    for (const f of flows) {
      const me: Place = [lon!, lat!], [start, end] = f.supporting ? [f.at, me] : [me, f.at];
      const shape = flow(start, end, zoom, f.supporting ? [RIMS.linked, RIMS.selected] : [RIMS.selected, RIMS.linked]);
      if (!shape) continue;
      addPair(map, f.from, f.to);
      curves.push({ type: "Feature", geometry: { type: "LineString", coordinates: shape.path },
        properties: { from: f.from, to: f.to, p: f.object.p ?? 0 } });
      if (shape.heading !== null) ends.push(point(...end, { to: f.to, chosen: f.supporting, heading: shape.heading }));
    }
    setData(map, "links", collection(curves));
    setData(map, "links-ends", collection(ends));
  }, [map, lon, lat, flows, zoom]);

  useEffect(() => {
    if (!map || lon == null || lat == null) return;
    const inView = map.getBounds().contains([lon, lat]);
    if (!inView || map.getZoom() < 9) map.easeTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), 12.5), duration: 700 });
  }, [map, lon, lat]);
  useEffect(() => {
    if (!map || lon == null || lat == null) return;
    const centre = () => {
      if (!flows.length) return void map.easeTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), 14), duration: 700 });
      const around = new LngLatBounds([lon, lat], [lon, lat]); // with what it relies on and supports, so the links show
      for (const { object: o } of flows) around.extend([o.lon!, o.lat!]);
      map.fitBounds(around, { padding: { top: 90, right: 90, bottom: 150, left: 90 }, maxZoom: 17, duration: 700 });
    };
    addEventListener("resilink:centre", centre);
    return () => removeEventListener("resilink:centre", centre);
  }, [map, lon, lat, flows]);

  // what the pointer is on in another panel
  const { data: other } = useObject(hovered && !over && view === "map" ? hovered : null);
  useEffect(() => {
    if (!map) return;
    const g = other && sameRef(other, hovered) ? other.geometry : null;
    setData(map, "hovered", g?.lon != null && g.lat != null ? collection([point(g.lon, g.lat)]) : none);
  }, [map, other, hovered]);

  useEffect(() => {
    if (!map) return;
    const pick = (x: number, y: number) => {
      const found = map.queryRenderedFeatures([[x - 4, y - 4], [x + 4, y + 4]], {
        layers: map.getStyle().layers.map((l) => l.id).filter((id) => id === "set" || id === "linked" || (id.startsWith("t:") && id !== "t:admin:line")),
      });
      const rank = (f: MapGeoJSONFeature) => (f.source === "linked" ? 0 : f.source === "set" ? 1 : f.geometry.type === "Point" ? 2 : f.geometry.type.endsWith("LineString") ? 3 : 4);
      for (const f of found.sort((a, b) => rank(a) - rank(b))) {
        const ref = refOf(f, release);
        if (ref) return { ref, quick: String(f.properties.title ?? f.properties.name ?? "") || (onto?.class_labels[String(f.properties.class)] ?? typeInfo(ref.type).plural) };
      }
      return null;
    };
    const { hover, select } = useWorkspace.getState();
    const move = (e: { point: { x: number; y: number } }) => {
      const hit = pick(e.point.x, e.point.y);
      map.getCanvas().style.cursor = hit ? "pointer" : "";
      setOver((now) => (hit ? { x: e.point.x, y: e.point.y, ref: now && sameRef(now.ref, hit.ref) ? now.ref : hit.ref, quick: hit.quick } : null));
      hover(hit?.ref ?? null);
    };
    const click = (e: { point: { x: number; y: number } }) => {
      const hit = pick(e.point.x, e.point.y);
      if (hit) select(hit.ref);
    };
    const leave = () => {
      setOver(null);
      hover(null);
    };
    map.on("mousemove", move);
    map.on("click", click);
    map.on("mouseout", leave);
    map.on("movestart", leave);
    return () => {
      map.off("mousemove", move);
      map.off("click", click);
      map.off("mouseout", leave);
      map.off("movestart", leave);
    };
  }, [map, release, onto]);

  const source = useSourceInUse();
  const waiting = layers.filter((l) => isOn(l.id, l.on) && l.minzoom > zoom && l.group === "Networks");
  const narrowed = query !== "" || Object.keys(filters).length > 0;
  const sampled = geographic && narrowed && set && set.shown < set.total;
  return (
    <div className={`map-view${dark ? " dark" : ""}`} data-ready={map ? "yes" : "no"}>
      <div ref={box} className="map-canvas" />
      <PopoverNext placement="bottom-start" content={
        <div className="layers">
          {(["Networks", "Hazards", "Context"] as const).map((group) => (
            <section key={group}>
              <h3>{group}</h3>
              {layers.filter((l) => l.group === group).map((l) => (
                <Checkbox key={l.id} checked={isOn(l.id, l.on)} onChange={(e) => setChosen({ ...chosen, [l.id]: e.currentTarget.checked })}>
                  <i className="dot" style={{ background: l.color }} /> {l.label}
                </Checkbox>
              ))}
              {!layers.some((l) => l.group === group) && <p className="quiet">Not built for this release.</p>}
            </section>
          ))}
          <RadioGroup label="Background" selectedValue={base} onChange={(e) => setBase(e.currentTarget.value as Basemap)}>
            <Radio label="Plan" value="plan" />
            <Radio label="Aerial photo" value="photo" />
            <Radio label="None" value="none" />
          </RadioGroup>
        </div>
      }>
        <Button className="layers-button" icon="layers" text="Layers" size="small" />
      </PopoverNext>
      {(waiting.length > 0 || sampled) && (
        <p className="hint">
          {waiting.length > 0 && <><Icon icon="zoom-in" size={12} /> Zoom in for {waiting.map((l) => l.label).join(" · ")} </>}
          {sampled && `${set.shown.toLocaleString("en-GB")} of ${set.total.toLocaleString("en-GB")} are drawn as points.`}
        </p>
      )}
      {!geographic && <p className="hint">{typeInfo(type).plural} have no position. The table and graph show them.</p>}
      {pairs.length > 0 && (
        <div className="flow-legend" role="note">
          {pairs.map(({ from, to }) => (
            <div key={`${from}>${to}`}><FlowSample from={from} to={to} /> {systemLabel(from)} supports {systemLabel(to).toLowerCase()}</div>
          ))}
          <p className="quiet">Thicker when more likely. The arrow points to the asset that relies on the other. From: {source?.title}.</p>
        </div>
      )}
      {over && <HoverCard key={refKey(over.ref)} at={over} target={over.ref} quick={over.quick} />}
    </div>
  );
}
