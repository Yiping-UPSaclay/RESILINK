// One state for every panel: what is explored (a type, words, filters) and what is selected. The list, map, graph,
// table and object panel all read it, so choosing something in one shows it in the others.
import { create } from "zustand";
import type { MeasureId, Ref } from "./api";
import { isPage } from "./studies";

export type View = "page" | "map" | "graph" | "table";
export type Filters = Record<string, string[]>;

export interface Exploration {
  type: string;
  query: string;
  filters: Filters;
}

export interface Place extends Exploration {
  release: string;
  view: View;
  selected: Ref | null;
  page: Ref | null; // the study, method, paper or question in the middle of the screen; none: all the questions
  links: string; // the dependency source the links come from; empty: the approved one
  run: string; // the run whose results are shown; empty: none
  scenario: string; // one of its scenarios, or YEAR; empty: the costliest
  system: string;
  measure: MeasureId;
}

/** The form that is open: what it adds, and what the place it was opened from already says. */
export interface Adding {
  what: "study" | "method" | "answer";
  question?: string;
  study?: string;
}

export const YEAR = "annual"; // an average year, among the scenarios of a run

interface Workspace extends Place {
  clearance: string;
  dark: boolean;
  hovered: Ref | null;
  adding: Adding | null;
  past: Ref[];
  future: Ref[];
  explore: (next: Partial<Exploration>) => void;
  toggleFilter: (property: string, value: string) => void;
  select: (ref: Ref | null) => void;
  back: () => void;
  forward: () => void;
  hover: (ref: Ref | null) => void;
  add: (adding: Adding | null) => void;
  setView: (view: View) => void;
  setRelease: (release: string) => void;
  setLinks: (links: string) => void;
  showRun: (run: string, release: string) => void;
  showResults: (what: Partial<Pick<Place, "run" | "scenario" | "system" | "measure">>) => void;
  setClearance: (clearance: string) => void;
  toggleDark: () => void;
  go: (place: Partial<Place>) => void;
}

export const sameRef = (a: Ref | null | undefined, b: Ref | null | undefined): boolean =>
  !!a && !!b && a.type === b.type && a.id === b.id && (a.release ?? null) === (b.release ?? null);

const MEASURES: MeasureId[] = ["p_disruption", "mean_outage_h", "people_hours", "avoided_h", "avoided_people_hours"];
const SCOPED = ["asset", "line", "commune", "hazard_scenario"]; // what belongs to a release, and lies on the map

/** What the middle of the screen shows once an object is opened: its page, or the map for what lies on one. Anything else
 * (a run, an assumption) opens beside what is being read. */
export function shownFor(ref: Ref | null, s: Pick<Place, "view" | "page">): Partial<Place> {
  if (ref && isPage(ref.type)) return { page: ref, ...(s.view === "graph" ? {} : { view: "page" as View }) };
  return ref && s.view === "page" && SCOPED.includes(ref.type) ? { view: "map" } : {};
}

export const refKey = (r: Ref): string => `${r.type}:${r.release ?? ""}:${r.id}`;

/** The state worth sharing, as the page's address: a copied link opens the same objects. */
export function toHash(p: Place): string {
  const q = new URLSearchParams();
  if (p.release) q.set("release", p.release);
  q.set("type", p.type);
  if (p.query) q.set("q", p.query);
  if (p.view !== "map") q.set("view", p.view);
  if (p.links) q.set("links", p.links);
  if (p.run) {
    q.set("run", p.run);
    if (p.scenario) q.set("scenario", p.scenario);
    q.set("system", p.system);
    q.set("measure", p.measure);
  }
  for (const [property, values] of Object.entries(p.filters)) for (const v of values) q.append(`f.${property}`, v);
  if (p.selected) {
    q.set("open", `${p.selected.type}:${p.selected.id}`);
    if (p.selected.release && p.selected.release !== p.release) q.set("openRelease", p.selected.release);
  }
  if (p.view === "page" && p.page && !sameRef(p.page, p.selected)) q.set("page", `${p.page.type}:${p.page.id}`);
  return `#${q.toString()}`;
}

export function fromHash(hash: string): Partial<Place> {
  const q = new URLSearchParams(hash.replace(/^#/, ""));
  const place: Partial<Place> = {};
  const release = q.get("release");
  if (release) place.release = release;
  const type = q.get("type");
  if (type) place.type = type;
  if (q.has("q")) place.query = q.get("q") ?? "";
  const view = q.get("view");
  if (view === "graph" || view === "table" || view === "map" || view === "page") place.view = view;
  const links = q.get("links");
  if (links) place.links = links;
  const run = q.get("run");
  if (run) {
    place.run = run;
    place.scenario = q.get("scenario") ?? "";
    place.system = q.get("system") ?? "elec";
    const measure = MEASURES.find((m) => m === q.get("measure"));
    if (measure) place.measure = measure;
  }
  const filters: Filters = {};
  for (const [k, v] of q) if (k.startsWith("f.")) (filters[k.slice(2)] ??= []).push(v);
  if (Object.keys(filters).length) place.filters = filters;
  const named = (key: string): Ref | null => {
    const text = q.get(key) ?? "";
    const cut = text.indexOf(":");
    return cut > 0 ? { type: text.slice(0, cut), id: text.slice(cut + 1), release: null } : null;
  };
  const open = named("open");
  if (open) place.selected = { ...open, release: q.get("openRelease") ?? (SCOPED.includes(open.type) ? release : null) };
  const page = named("page") ?? (isPage(open?.type) ? open : null);
  if (page) place.page = page;
  if (page && !view) place.view = "page";
  return place;
}

const remembered = (key: string): string | null => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const remember = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    // private window: the choice lasts for this visit only
  }
};

export const useWorkspace = create<Workspace>((set, get) => ({
  release: "",
  clearance: "internal",
  type: "asset",
  query: "",
  filters: {},
  view: "map",
  selected: null,
  page: null,
  links: "",
  run: "",
  scenario: "",
  system: "elec",
  measure: "mean_outage_h",
  hovered: null,
  adding: null,
  past: [],
  future: [],
  dark: remembered("resilink.dark") === "1",
  explore: (next) =>
    set((s) => ({
      type: next.type ?? s.type,
      query: next.query ?? (next.type && next.type !== s.type ? "" : s.query),
      filters: next.filters ?? (next.type && next.type !== s.type ? {} : s.filters),
      ...(next.type && isPage(next.type) ? { view: "page" as View, page: null } : {}), // the questions, the methods
      ...(next.type && s.view === "page" && SCOPED.includes(next.type) ? { view: "map" as View } : {}),
    })),
  toggleFilter: (property, value) =>
    set((s) => {
      const now = s.filters[property] ?? [];
      const next = now.includes(value) ? now.filter((v) => v !== value) : [...now, value];
      const filters = { ...s.filters, [property]: next };
      if (!next.length) delete filters[property];
      return { filters };
    }),
  select: (ref) =>
    set((s) =>
      sameRef(ref, s.selected)
        ? shownFor(ref, s)
        : { ...shownFor(ref, s), selected: ref, past: s.selected ? [...s.past.slice(-49), s.selected] : s.past, future: [] },
    ),
  back: () =>
    set((s) => {
      const prev = s.past.at(-1);
      return prev
        ? { ...shownFor(prev, s), selected: prev, past: s.past.slice(0, -1), future: s.selected ? [s.selected, ...s.future] : s.future }
        : {};
    }),
  forward: () =>
    set((s) => {
      const [next, ...rest] = s.future;
      return next ? { ...shownFor(next, s), selected: next, future: rest, past: s.selected ? [...s.past, s.selected] : s.past } : {};
    }),
  hover: (hovered) => set((s) => (hovered === s.hovered || sameRef(hovered, s.hovered) ? {} : { hovered })),
  add: (adding) => set({ adding }),
  setView: (view) => set({ view }),
  setRelease: (release) =>
    set((s) => ({ release, filters: {}, links: "", run: "", scenario: "", past: [], future: [], selected: s.selected?.release ? null : s.selected })),
  setLinks: (links) => set({ links }),
  showRun: (run, release) => {
    if (release !== get().release) get().setRelease(release); // a run speaks of the data it was made on
    set({ run, scenario: "" });
  },
  showResults: (what) => set(what),
  setClearance: (clearance) => set({ clearance, selected: null, page: null, links: "", run: "", scenario: "", past: [], future: [] }),
  toggleDark: () =>
    set((s) => {
      remember("resilink.dark", s.dark ? "0" : "1");
      return { dark: !s.dark };
    }),
  go: (place) => set(place),
}));
