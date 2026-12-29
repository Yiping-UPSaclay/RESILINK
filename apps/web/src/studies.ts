// Questions, methods, studies and papers as the lab gives them (studies.*, methods.*, papers.* operations), and how a
// comparison is written. No figure is computed here: a bar's width is the only arithmetic.
import type { IconName } from "@blueprintjs/icons";
import type { Band, Ref } from "./api";
import { SYSTEMS } from "./labels";
import { duration, range, rounded } from "./results";

export interface MethodBrief {
  method_id: string;
  title: string;
  way: Way;
  gives: string;
  paper: string | null;
  paper_id: string | null;
  step: string;
  origin: Origin;
}
export type Origin = "lab" | "this computer";
export type Way = "simulation" | "reference" | "installed" | "by file" | "planned";

export interface Question {
  question_id: string;
  when: string;
  text: string;
  about: string;
  gives: string[];
  actions: string[];
  cannot: string; // why no study can ask it yet
  methods: MethodBrief[];
  studies: { study_id: string; title: string; release: string; origin: string; answers: number }[];
}

export interface Change extends Band {
  share: number | null;
  clear: boolean; // more than chance would give
  most_in?: string; // the system where most of the change is, when all are counted together
  most_share?: number;
}

export interface AnswerRow {
  answer_id: string;
  title: string;
  method: string;
  method_title: string;
  kind: "simulation" | "plan" | "finding";
  way: "computed" | "by file";
  readable: boolean; // what it lists may be read with this clearance
  computed: boolean;
  run_id: string | null;
  actions: number | null;
  by_action: Record<string, number>;
  cost: number | null;
  loss: Band | null;
  worst: number | null;
  change: Change | null;
  objective: { name: string; value: number; unit: string } | null;
  notes: string[];
  solve_s: number | null;
  evaluate_s: number | null;
  worlds: number | null;
  created_at: string | null;
}

export interface Study {
  study_id: string;
  title: string;
  about: string;
  origin: "lab" | "this computer" | "runs" | "problem";
  problem: string;
  question_id: string;
  question: string;
  release: string;
  simulation: { experiment: string; worlds: number; file: string | null } | null;
  actions: string[];
  limits: { max_actions?: number; budget?: number; unit?: string };
  assumptions: string[];
  takes_answers: boolean;
  file: string; // where a study of this computer is written, in the data folder
  waiting: { answers: string[]; again: boolean; worlds: number; seconds: number; problem: string } | null; // what is still to compute
  scenarios: { scenario_id: string; title: string }[];
  scenario_id: string;
  systems: string[];
  system: string;
  unit: string;
  against: string;
  answers: AnswerRow[];
}

export interface AnswerContent {
  kind: string;
  total: number;
  actions: { action: string; asset: string; type: string; title: string; hours?: number | null }[];
  finding: { title: string; value_name: string; unit: string; x_name: string; rows: Record<string, string | number>[] } | null;
}

export interface Check {
  id: string;
  title: string;
  state: "yes" | "not yet" | "not applicable";
  about: string;
  events?: { score_id: string; event: string }[];
}

export interface Method extends Omit<MethodBrief, "paper" | "paper_id"> {
  version: string;
  maturity: string;
  summary: string;
  paper: { paper_id: string; short: string; title: string; read: string } | null;
  actions: string[];
  questions: { question_id: string; text: string }[];
  needs: { what: string; table: string; columns: Record<string, string>; here: boolean | null }[];
  needs_from: string;
  simplifies: string;
  assumptions: string[];
  settings_about: string;
  validation: Check[];
  studies: { study_id: string; title: string; release: string; answers: number }[];
  file: string;
}

/** A simulation a new study can start from. */
export interface Start {
  study_id: string;
  title: string;
  release: string;
  territory: string;
  hazard: string;
  scenarios: { scenario_id: string; title: string }[];
  chosen: string[];
}
export interface MethodChoice {
  method_id: string;
  title: string;
  way: Way;
  can: boolean;
  why: string;
}
export interface StudyDraft {
  question_id: string;
  start_from: string;
  scenarios: string[];
  actions: string[];
  max_actions: number | null;
  methods: string[];
  title: string;
  about: string;
}

export interface Paper {
  paper_id: string;
  title: string;
  short: string;
  authors: string[];
  journal: string;
  year: number;
  summary: string;
  read: string;
  doi_url: string;
  hal_url: string | null;
  origin: Origin;
  parts: { brings: string; becomes: string; status: string; step: string; method_id: string | null }[];
}

export const WAYS: Record<Way, { label: string; about: string }> = {
  simulation: { label: "The lab's simulation", about: "It judges every plan" },
  reference: { label: "Reference", about: "What the others are compared with" },
  installed: { label: "Runs in the lab", about: "Installed: a study can compute its answer" },
  "by file": { label: "By file", about: "Its answer is made outside the lab and brought as a file" },
  planned: { label: "Planned", about: "Not in the lab yet" },
};

export const ACTIONS: Record<string, { label: string; plural: string; may: string }> = {
  protect: { label: "Protect", plural: "protected", may: "protect an asset or a line from the hazard" },
  add_backup: { label: "Add backup power", plural: "given backup power", may: "give backup power to an asset that relies on another system" },
};
export const actionLabel = (a: string): string => ACTIONS[a]?.label ?? a.replaceAll("_", " ");

export const WHEN: Record<string, string> = {
  "any time": "At any time", before: "Before an event", after: "After an event", "over years": "Over the years",
};

/** The kinds of things that open as a page of their own, in the middle of the screen. */
export const PAGES: Record<string, { label: string; icon: IconName }> = {
  study: { label: "Study", icon: "comparison" },
  result: { label: "Study", icon: "comparison" },
  method: { label: "Method", icon: "wrench" },
  paper: { label: "Paper", icon: "manual" },
  question: { label: "Question", icon: "help" },
};
export const isPage = (type: string | undefined): boolean => !!type && type in PAGES;

export const studyOf = (ref: Ref): { study: string; answer: string | null } => {
  const cut = ref.type === "result" ? ref.id.indexOf("/") : -1;
  return cut > 0 ? { study: ref.id.slice(0, cut), answer: ref.id.slice(cut + 1) } : { study: ref.id, answer: null };
};

/** 'at most 20 actions', 'a budget of 60 M€', or nothing. */
export function limitsText(l: Study["limits"]): string {
  return [l.max_actions ? `at most ${l.max_actions} actions` : "", l.budget ? `a budget of ${l.budget.toLocaleString("en-GB")} ${l.unit ?? ""}`.trim() : ""]
    .filter(Boolean).join(" and ");
}

/** What a plan does, in words: '18 protected, 2 given backup power'. */
export function planText(a: Pick<AnswerRow, "actions" | "by_action">): string {
  if (a.actions === null) return "";
  if (!a.actions) return "No action";
  const order = Object.keys(ACTIONS);
  return Object.entries(a.by_action).sort(([x], [y]) => order.indexOf(x) - order.indexOf(y)).map(([k, n]) => `${n} ${ACTIONS[k]?.plural ?? k}`).join(", ");
}

/** A change as people say it: '−37%', and whether it is more than chance. The sign is that of the loss. */
export function changeText(c: Change | null): { main: string; about: string; tone: "good" | "bad" | "none" } {
  if (!c) return { main: "", about: "", tone: "none" };
  if (c.value === 0) return { main: "No change", about: "", tone: "none" };
  const less = c.value < 0;
  const share = c.share === null ? "" : Math.abs(c.share) < 0.005 ? "under 1%" : `${Math.round(Math.abs(c.share) * 100)}%`;
  const amount = rounded(Math.abs(c.value));
  const band = range({ value: Math.abs(c.value), p05: Math.min(Math.abs(c.p05!), Math.abs(c.p95!)), p95: Math.max(Math.abs(c.p05!), Math.abs(c.p95!)) });
  const mixed = c.p05! < 0 && c.p95! > 0; // for some values of the uncertain inputs the plan loses more
  if (!c.clear) return { main: "Not clear", about: `${amount} ${less ? "less" : "more"}: could be chance`, tone: "none" };
  return { main: `${share ? `${share} ` : `${amount} `}${less ? "less" : "more"}`, about: mixed ? `${amount} ${less ? "less" : "more"} on average, but not always` : `${band} ${less ? "less" : "more"}`,
    tone: less ? "good" : "bad" };
}

/** Where a change is, when one system has most of it: "nearly all in gas". */
export function whereText(c: Change | null): string {
  if (!c?.clear || !c.most_in || !c.most_share || c.most_share < 0.5) return "";
  return `${c.most_share >= 0.95 ? "nearly all" : "mostly"} in ${(SYSTEMS[c.most_in]?.label ?? c.most_in).toLowerCase()}`;
}

/** Computing time as people say it. */
export const took = (seconds: number | null): string =>
  seconds === null ? "" : seconds < 1 ? "under 1 s" : seconds < 90 ? `${Math.round(seconds)} s` : duration(seconds / 3600);
