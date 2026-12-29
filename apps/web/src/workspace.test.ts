import { describe, expect, it } from "vitest";
import type { Brief, LabObject, Measure, Positions, Ref, Tileset } from "./api";
import { flow, type Place } from "./flow";
import { emptyGraph, lineageAsGraph, openInGraph } from "./graph";
import { depth, DEPTHS, floodOf, hazardsShown, often, OFTEN, WATER } from "./hazards";
import { about, clock, textOf } from "./jobs";
import { formatValue, propertyLabel } from "./labels";
import { height, layerOf } from "./mapStyle";
import { AVOIDED, classes, fill, inBrief, measured, named, RAMP, range, rounded, touched } from "./results";
import { fromHash, toHash, useWorkspace, type Place as Address } from "./store";
import { changeText, limitsText, planText, studyOf, took, whereText } from "./studies";

const brief = (id: string, p?: number): Brief => ({
  type: "asset", id, release: "r", title: id.toUpperCase(), summary: { layer: "elec", class: "sub_mv_lv" }, p,
});
const site: LabObject = {
  type: "asset", id: "site", release: "r", label: "Asset", title: "Site", tier: "internal", description: "",
  properties: { layer: "telecom", class: "mobile_site" }, geometry: null,
  links: [
    { link: "relies_on", direction: "forward", label: "relies on", target_type: "asset", target_label: "Asset",
      lineage: false, count: 7, sample: [brief("a", 0.6), brief("b", 0.004)] },
    { link: "asset_rules", direction: "forward", label: "rules", target_type: "rule", target_label: "Rule",
      lineage: false, count: 1, sample: [{ ...brief("R-1"), type: "rule", release: null }] },
  ],
};
const links = [{ id: "relies_on", from: "asset", to: "asset", label: "relies on", reverse_label: "supports", lineage: false }];

describe("graph", () => {
  it("draws a few linked objects, the rest as one node, and the link's probability", () => {
    const g = openInGraph(emptyGraph(), site, links, { sub_mv_lv: "MV/LV substation" }, new Set(["infrastructure"]));
    expect([...g.nodes.values()].map((n) => n.title)).toEqual(["Site", "A", "B", "+5 more"]);
    expect([...g.edges.values()].map((e) => e.label)).toEqual(["supports 60%", "supports <1%", "supports"]);
    expect(g.nodes.get("asset:r:a")?.kind).toBe("MV/LV substation");
  });
  it("points a link the same way from either end, so opening both ends draws it once", () => {
    const back: LabObject = { ...site, id: "a", title: "A", links: [
      { ...site.links[0]!, direction: "reverse", label: "supports", count: 1, sample: [brief("site", 0.6)] }] };
    const families = new Set(["infrastructure"] as const);
    const both = openInGraph(openInGraph(emptyGraph(), site, links, {}, families), back, links, {}, families);
    expect(both.edges.size).toBe(3);
    expect(both.edges.get("relies_on|asset:r:a|asset:r:site")).toMatchObject({ from: "asset:r:a", to: "asset:r:site" });
  });
  it("draws a dependency from the supporting system's colour to the colour of the one relying on it", () => {
    const g = openInGraph(emptyGraph(), site, links, {}, new Set(["infrastructure"]));
    expect(g.edges.get("relies_on|asset:r:a|asset:r:site")?.colors).toEqual(["#e69f00", "#cc79a7"]);
  });
  it("draws lineage from sources to results", () => {
    const g = lineageAsGraph({ root: "run", nodes: [], edges: [{ from: "run", to: "release", label: "ran on" }] });
    expect([...g.edges.values()][0]).toMatchObject({ from: "release", to: "run" });
  });
});

describe("a dependency on the map", () => {
  const west: Place = [5.0, 43.5], east: Place = [5.02, 43.5]; // 1.6 km
  const at = (zoom: number, from = west, to = east) => flow(from, to, zoom, [7, 14])!;
  const pixels = (degrees: number, zoom: number) => (degrees / 360) * 512 * 2 ** zoom;

  it("curves to the left of the way it goes, so the two ways between two assets stay apart", () => {
    expect(at(14).path[16]![1]).toBeGreaterThan(43.502);
    expect(at(14, east, west).path[16]![1]).toBeLessThan(43.498);
  });
  it("starts and ends at the edges of the circles, whatever the zoom", () => {
    for (const zoom of [13, 14, 17]) {
      const { path } = at(zoom);
      expect(pixels(path[0]![0] - west[0], zoom)).toBeGreaterThan(4);
      expect(pixels(path[0]![0] - west[0], zoom)).toBeLessThan(9);
      expect(pixels(east[0] - path.at(-1)![0], zoom)).toBeGreaterThan(14); // the arrow is in between
    }
  });
  it("points at the asset that relies on the other, and has no arrow when there is no room for one", () => {
    expect(at(14).heading).toBeGreaterThan(95); // east, turning south
    expect(at(14).heading).toBeLessThan(125);
    expect(at(8).heading).toBeNull();
    expect(at(8).path[0]![0]).toBeCloseTo(west[0], 9); // drawn from one to the other all the same
  });
  it("is not drawn between two assets at one place", () => expect(flow(west, west, 14, [7, 14])).toBeNull());
});

describe("address", () => {
  it("brings back what was on screen", () => {
    const place: Address = { release: "r-1", type: "asset", query: "berre étang", view: "graph", links: "from_a_file",
      filters: { class: ["mobile_site", "exchange"] }, selected: { type: "asset", id: "x:y:1", release: "r-1" },
      run: "run-1", scenario: "annual", system: "gas", measure: "people_hours", page: null };
    expect({ page: null, ...fromHash(toHash(place)) }).toEqual(place);
  });
  it("keeps objects outside releases free of one", () => {
    expect(fromHash("#release=r&type=rule&open=rule:R-TEL-01").selected).toEqual({ type: "rule", id: "R-TEL-01", release: null });
  });
});

describe("pages", () => {
  const at = () => useWorkspace.getState();
  const study: Ref = { type: "study", id: "s", release: null };
  it("opens a study in the middle, keeps it while details open beside, and leaves it for a place", () => {
    at().go({ view: "map", page: null, selected: null });
    at().select(study);
    expect(at()).toMatchObject({ view: "page", page: study });
    at().select({ type: "assumption", id: "A-1", release: null });
    expect(at()).toMatchObject({ view: "page", page: study });
    expect(fromHash(toHash(at()))).toMatchObject({ view: "page", page: study, selected: { type: "assumption", id: "A-1" } });
    at().select({ type: "asset", id: "x", release: "r" });
    expect(at().view).toBe("map");
    at().back(); at().back();
    expect(at()).toMatchObject({ view: "page", page: study, selected: study });
  });
  it("does not leave a graph that is being followed", () => {
    at().go({ view: "graph", selected: null });
    at().select({ type: "method", id: "m", release: null });
    expect(at().view).toBe("graph");
  });
  it("starts from the questions, and goes back to the map for what lies on it", () => {
    at().explore({ type: "study" });
    expect(at()).toMatchObject({ view: "page", page: null });
    at().explore({ type: "asset" });
    expect(at().view).toBe("map");
  });
  it("opens the page of a copied link that says only what is open", () => {
    expect(fromHash("#type=study&open=study:s")).toMatchObject({ view: "page", page: study });
    expect(studyOf({ type: "result", id: "s/plan-1", release: null })).toEqual({ study: "s", answer: "plan-1" });
  });
});

describe("a comparison", () => {
  const change = (value: number, p05: number, p95: number, clear = true, share: number | null = value / 1000) => ({ value, p05, p95, clear, share });
  it("says less or more, and never sells chance as an effect", () => {
    expect(changeText(change(-370, -500, -200))).toEqual({ main: "37% less", about: "200 to 500 less", tone: "good" });
    expect(changeText(change(120, 50, 180))).toMatchObject({ main: "12% more", tone: "bad" });
    expect(changeText(change(-20, -60, 30, false))).toEqual({ main: "Not clear", about: "20 less: could be chance", tone: "none" });
    expect(changeText(change(-90, -300, 40)).about).toBe("90 less on average, but not always");
    expect(changeText(change(0, 0, 0, false))).toMatchObject({ main: "No change" });
    expect(changeText(null).main).toBe("");
    const mostly = (most_share: number, clear = true) => whereText({ ...change(-370, -500, -200, clear), most_in: "gas", most_share });
    expect([mostly(0.99), mostly(0.7), mostly(0.4), mostly(0.99, false)]).toEqual(["nearly all in gas", "mostly in gas", "", ""]);
  });
  it("says what a plan does and what limits it", () => {
    expect(planText({ actions: 3, by_action: { protect: 2, add_backup: 1 } })).toBe("2 protected, 1 given backup power");
    expect(planText({ actions: 0, by_action: {} })).toBe("No action");
    expect(limitsText({ max_actions: 20 })).toBe("at most 20 actions");
    expect(limitsText({ budget: 60, unit: "M€" })).toBe("a budget of 60 M€");
    expect([0.02, 45, 1731, null].map(took)).toEqual(["under 1 s", "45 s", "29 min", ""]);
  });
  it("colours what is avoided in another hue, and leaves out what is not touched", () => {
    const m: Measure = { id: "avoided_h", label: "", unit: "", breaks: [1, 6] };
    expect(fill(m, false)).toEqual(["step", ["to-number", ["get", "avoided_h"]], AVOIDED.light[0], 1, AVOIDED.light[1], 6, AVOIDED.light[2]]);
    expect(classes(m)).toEqual(["under 1 h", "1 to 6 h", "6 h or more"]);
    expect(touched(m)).toEqual(["!=", ["to-number", ["get", "avoided_h"]], 0]);
    expect(inBrief([{ ...m, id: "people_hours" }, { ...m, id: "mean_outage_h" }, m]).map((x) => x.id)).toEqual(["mean_outage_h", "avoided_h"]);
  });
});

describe("state", () => {
  it("goes back and forward through the objects opened", () => {
    const s = useWorkspace.getState();
    for (const id of ["1", "2", "3"]) s.select({ type: "run", id, release: null });
    s.back(); s.back();
    expect(useWorkspace.getState().selected?.id).toBe("1");
    s.forward();
    expect(useWorkspace.getState().selected?.id).toBe("2");
  });
  it("clears words and filters when the kind of object changes", () => {
    const s = useWorkspace.getState();
    s.explore({ query: "x", filters: { class: ["a"] } });
    s.explore({ type: "run" });
    expect(useWorkspace.getState()).toMatchObject({ type: "run", query: "", filters: {} });
  });
});

describe("results", () => {
  const chance: Measure = { id: "p_disruption", label: "Chance", unit: "", breaks: [0.01, 0.05, 0.2] };
  const hours: Measure = { id: "mean_outage_h", label: "Hours", unit: "", breaks: [1 / 6, 1, 6] };
  it("moves to the data a run was made on, and leaves it with the results hidden", () => {
    const s = useWorkspace.getState();
    s.setRelease("t-2");
    s.showResults({ scenario: "annual", system: "gas" });
    s.showRun("run-9", "t-1");
    expect(useWorkspace.getState()).toMatchObject({ run: "run-9", release: "t-1", scenario: "", system: "gas" });
    s.setRelease("t-2");
    expect(useWorkspace.getState()).toMatchObject({ run: "", release: "t-2" });
  });
  it("has a legend entry for every colour on the map", () => {
    expect(classes(chance)).toEqual(["under 1%", "1 to 5%", "5 to 20%", "20% or more"]);
    expect(classes(hours)).toEqual(["under 10 min", "10 min to 1 h", "1 to 6 h", "6 h or more"]);
    expect(fill(hours, false)).toEqual(["step", ["to-number", ["get", "mean_outage_h"]], RAMP.light[0], 1 / 6, RAMP.light[1], 1, RAMP.light[2], 6, RAMP.light[3]]);
  });
  it("finds a scenario by the words people see", () => {
    expect(named("River flood, 1,000 years", "100")).toBe(false);
    expect(named("River flood, 1,000 years", "1000 river")).toBe(true);
    expect(named("Éguilles fire, 16 July 2017", "2017 eguilles")).toBe(true);
  });
  it("writes no more figures than a simulation can claim", () => {
    expect(rounded(12345.6)).toBe("12,300");
    expect(rounded(0.0321)).toBe("0.032");
    expect(measured(chance, 0.004)).toBe("<1%");
    expect(rounded(7_984_321)).toBe("7.98 million");
    expect(measured(hours, null)).toBe("–");
    expect([0, 0.0014, 0.41, 34.6].map((h) => measured(hours, h))).toEqual(["0", "<1 min", "25 min", "35 h"]);
    expect(range({ value: 5, p05: 1.234, p95: 987.6 })).toBe("1.2 to 988");
    expect(range({ value: 5e6, p05: 4.29e6, p95: 5.83e6 })).toBe("4.29 to 5.83 million");
  });
});

describe("hazards on the map", () => {
  const tiles = ["wildfire_zones", "hazard_flood_tri_river_rp10", "hazard_flood_tri_river_rp1000", "hazard_flood_tri_sea_rp100cc", "hazard_wildfire", "elec_hv"]
    .map((name) => ({ name, zooms: [8, 14] }) as unknown as Tileset);
  const listed = (...ids: string[]) => ({ type: "hazard_scenario", ids }) as unknown as Positions;
  const open = (id: string): Ref => ({ type: "hazard_scenario", id, release: "r" });

  it("draws the fires and floods that are listed, and no others", () => {
    expect(hazardsShown(tiles, listed("effis_1", "effis_2"), null, false)).toEqual({ floods: [], fires: ["effis_1", "effis_2"] });
    expect(hazardsShown(tiles, listed("tri_river_rp10", "tri_sea_rp100cc"), null, false).floods)
      .toEqual(["hazard_flood_tri_river_rp10", "hazard_flood_tri_sea_rp100cc"]);
    expect(hazardsShown(tiles, undefined, null, false)).toEqual({ floods: [], fires: [] });
    expect(hazardsShown(tiles, { ...listed("effis_1"), type: "asset" }, null, false).fires).toEqual([]);
  });
  it("draws the one that is open wherever it was opened from; an open flood takes the place of the others", () => {
    expect(hazardsShown(tiles, undefined, open("effis_1"), false).fires).toEqual(["effis_1"]);
    expect(hazardsShown(tiles, listed("tri_river_rp10", "tri_river_rp1000", "effis_1"), open("tri_river_rp10"), false))
      .toEqual({ floods: ["hazard_flood_tri_river_rp10"], fires: ["effis_1"] });
  });
  it("leaves the floods out while results are shown", () => {
    expect(hazardsShown(tiles, listed("tri_river_rp10", "effis_1"), null, true)).toEqual({ floods: [], fires: ["effis_1"] });
  });
  it("lays frequent floods over rare ones, darker, with a legend entry for every colour", () => {
    const [ten, thousand, future] = [1, 2, 3].map((i) => floodOf(tiles[i]!.name)!);
    expect([ten, future, thousand].map((f) => OFTEN[f!.often])).toEqual(["Once in 10 years", "Once in 100 years, future climate", "Once in 1,000 years"]);
    expect([...tiles].sort((a, b) => height(a.name) - height(b.name)).map((t) => t.name)).toEqual(["wildfire_zones", "hazard_flood_tri_river_rp1000",
      "hazard_flood_tri_sea_rp100cc", "hazard_flood_tri_river_rp10", "hazard_wildfire", "elec_hv"]);
    expect(often(ten!, false)).toBe(WATER.light[3]);
    expect((depth(false) as unknown[]).filter((v) => String(v).startsWith("#"))).toHaveLength(DEPTHS.length);
    expect(layerOf(tiles[3]!).label).toBe("Sea flood, 100 years, future climate");
  });
});

describe("labels", () => {
  it("shows values as people read them", () => {
    expect(formatValue("voltage_kv", 63)).toBe("63 kV");
    expect(formatValue("length_m", 1308.4)).toBe("1.3 km");
    expect(formatValue("in_core", true)).toBe("Yes");
    expect(formatValue("operator", null)).toBe("");
    expect(propertyLabel("code_commit")).toBe("Code commit");
    expect(propertyLabel("set_id")).toBe("Hazard map");
    expect(formatValue("season", 2017)).toBe("2017"); // a year, not 2,017
    expect(formatValue("hazard", "wildfire")).toBe("Wildfire");
  });
});

describe("adding (ADR-0015)", () => {
  it("says about how long, never more precisely than the estimate", () => {
    expect([3, 25, 85, 281, 1731].map(about)).toEqual(["a few seconds", "about 30 s", "about 90 s", "about 5 min", "about 29 min"]);
    expect([5.9, 65, 600].map(clock)).toEqual(["5 s", "1 min 05 s", "10 min 00 s"]);
  });
  it("reads a file whatever the spreadsheet that saved it", () => {
    const bytes = (...b: number[]) => new Uint8Array(b).buffer;
    expect(textOf(bytes(0xc3, 0xa9))).toBe("é"); // UTF-8
    expect(textOf(bytes(0xe9, 0x3b))).toBe("é;"); // Excel's plain CSV
  });
});
