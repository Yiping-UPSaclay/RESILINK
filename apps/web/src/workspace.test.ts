import { describe, expect, it } from "vitest";
import type { Brief, LabObject } from "./api";
import { emptyGraph, lineageAsGraph, openInGraph } from "./graph";
import { formatValue, propertyLabel } from "./labels";
import { fromHash, toHash, useWorkspace, type Place } from "./store";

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
    expect([...g.edges.values()].map((e) => e.label)).toEqual(["relies on 60%", "relies on <1%", "relies on"]);
    expect(g.nodes.get("asset:r:a")?.kind).toBe("MV/LV substation");
  });
  it("points a link the same way from either end, so opening both ends draws it once", () => {
    const back: LabObject = { ...site, id: "a", title: "A", links: [
      { ...site.links[0]!, direction: "reverse", label: "supports", count: 1, sample: [brief("site", 0.6)] }] };
    const families = new Set(["infrastructure"] as const);
    const both = openInGraph(openInGraph(emptyGraph(), site, links, {}, families), back, links, {}, families);
    expect(both.edges.size).toBe(3);
    expect(both.edges.get("relies_on|asset:r:site|asset:r:a")?.from).toBe("asset:r:site");
  });
  it("draws lineage from sources to results", () => {
    const g = lineageAsGraph({ root: "run", nodes: [], edges: [{ from: "run", to: "release", label: "ran on" }] });
    expect([...g.edges.values()][0]).toMatchObject({ from: "release", to: "run" });
  });
});

describe("address", () => {
  it("brings back what was on screen", () => {
    const place: Place = { release: "r-1", type: "asset", query: "berre étang", view: "graph",
      filters: { class: ["mobile_site", "exchange"] }, selected: { type: "asset", id: "x:y:1", release: "r-1" } };
    expect(fromHash(toHash(place))).toEqual(place);
  });
  it("keeps objects outside releases free of one", () => {
    expect(fromHash("#release=r&type=rule&open=rule:R-TEL-01").selected).toEqual({ type: "rule", id: "R-TEL-01", release: null });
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

describe("labels", () => {
  it("shows values as people read them", () => {
    expect(formatValue("voltage_kv", 63)).toBe("63 kV");
    expect(formatValue("length_m", 1308.4)).toBe("1.3 km");
    expect(formatValue("in_core", true)).toBe("Yes");
    expect(formatValue("operator", null)).toBe("");
    expect(propertyLabel("fire_start")).toBe("Fire start");
  });
});
