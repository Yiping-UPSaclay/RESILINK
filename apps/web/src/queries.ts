// The lab's answers, cached: a release never changes, so what was read once shows at once.
import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  callOp,
  getSession,
  getTilesets,
  type DependencyComparison,
  type DependencySource,
  type Direction,
  type FindGroup,
  type LabObject,
  type Level,
  type LineageGraph,
  type ObjectSet,
  type Ontology,
  type PlaceResults,
  type Positions,
  type Ref,
  type ResultsMap,
  type Run,
  type RunScenarios,
} from "./api";
import type { AnswerContent, Method, MethodChoice, Paper, Question, Start, Study, StudyDraft } from "./studies";
import { useWorkspace, YEAR } from "./store";

export const PAGE = 100;

export const useSession = () => useQuery({ queryKey: ["session"], queryFn: getSession, staleTime: Infinity });

export const useOntology = () =>
  useQuery({
    queryKey: ["types"],
    queryFn: ({ signal }) => callOp<Ontology>("objects.types", {}, "public", signal),
    staleTime: Infinity,
  });

export const useReleases = () =>
  useQuery({
    queryKey: ["releases"],
    queryFn: ({ signal }) =>
      callOp<{ releases: { release_id: string; territory: string }[] }>("catalog.list_releases", {}, "public", signal),
  });

const scopeOf = (onto: Ontology | undefined, type: string) => onto?.types.find((t) => t.id === type);

export function useObjectSet() {
  const { type, query, filters, release, clearance } = useWorkspace();
  const { data: onto } = useOntology();
  const scoped = scopeOf(onto, type)?.scope === "release";
  return useInfiniteQuery({
    queryKey: ["set", clearance, scoped ? release : null, type, query, filters],
    queryFn: ({ pageParam, signal }) =>
      callOp<ObjectSet>(
        "objects.search",
        { type, release: scoped ? release : null, query, filters, limit: PAGE, offset: pageParam, with_geometry: true },
        clearance,
        signal,
      ),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (pages.length * PAGE < last.total ? pages.length * PAGE : undefined),
    enabled: !!onto && !!release,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[3] === type ? previous : undefined, // keep the list while typing, not across types
  });
}

export function usePositions() {
  const { type, query, filters, release, clearance } = useWorkspace();
  const { data: onto } = useOntology();
  const geographic = scopeOf(onto, type)?.geometry ?? false;
  return useQuery({
    queryKey: ["positions", clearance, release, type, query, filters],
    queryFn: ({ signal }) =>
      callOp<Positions>("objects.positions", { type, release, query, filters, limit: 5000 }, clearance, signal),
    enabled: geographic && !!release,
    placeholderData: keepPreviousData,
  });
}

export const useObject = (ref: Ref | null) => {
  const { clearance, release, links } = useWorkspace();
  return useQuery({
    queryKey: ["object", clearance, ref?.type, ref?.id, ref?.release ?? release, links],
    queryFn: ({ signal }) =>
      callOp<LabObject>("objects.get",
        { type: ref?.type, id: ref?.id, release: ref?.release ?? release, dependencies: links || null }, clearance, signal),
    placeholderData: (previous, previousQuery) => // the same object with other links: no blank while they are read
      previousQuery?.queryKey[2] === ref?.type && previousQuery?.queryKey[3] === ref?.id ? previous : undefined,
    enabled: !!ref && !!release,
  });
};

export const useLinked = (ref: Ref | null, link: string, direction: Direction, enabled = true) => {
  const { clearance, release, links } = useWorkspace();
  return useQuery({
    queryKey: ["linked", clearance, ref?.type, ref?.id, ref?.release ?? release, link, direction, links],
    queryFn: ({ signal }) =>
      callOp<ObjectSet & { target_type: string }>(
        "objects.links",
        { type: ref?.type, id: ref?.id, release: ref?.release ?? release, link, direction, limit: 100, dependencies: links || null },
        clearance,
        signal,
      ),
    enabled: enabled && !!ref && !!release,
  });
};

export const useSources = () => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["sources", clearance, release],
    queryFn: ({ signal }) =>
      callOp<{ sources: DependencySource[]; hidden: number }>("network.dependency_sources", { release }, clearance, signal),
    enabled: !!release,
  });
};

export const useComparison = (id: string) => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["comparison", clearance, release, id],
    queryFn: ({ signal }) =>
      callOp<DependencyComparison>("network.compare_dependencies", { release, b: id }, clearance, signal),
    enabled: !!release,
  });
};

export const useLineage = (ref: Ref | null, enabled: boolean) => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["lineage", clearance, ref?.type, ref?.id, ref?.release ?? release],
    queryFn: ({ signal }) =>
      callOp<LineageGraph>(
        "lineage.graph",
        { type: ref?.type, id: ref?.id, release: ref?.release ?? release, depth: 3 },
        clearance,
        signal,
      ),
    enabled: enabled && !!ref && !!release,
  });
};

/** The runs of this territory, whatever the release they were made on; newest first. */
export const useRuns = () => {
  const { clearance, release } = useWorkspace();
  const territory = (r: string) => r.split("-")[0];
  const { data, ...rest } = useQuery({
    queryKey: ["runs", clearance],
    queryFn: ({ signal }) => callOp<{ runs: Run[] }>("experiments.list_runs", {}, clearance, signal),
  });
  return { ...rest, data: data?.runs.filter((r) => territory(r.release) === territory(release)) };
};

export const useScenariosOf = (run: string) => {
  const { clearance } = useWorkspace();
  return useQuery({
    queryKey: ["scenarios", clearance, run],
    queryFn: ({ signal }) => callOp<RunScenarios>("experiments.run_scenarios", { run_id: run }, clearance, signal),
    enabled: !!run,
    staleTime: Infinity, // a run never changes
  });
};

/** What is shown of the chosen run: the scenario, the system, the measure, each with its description. */
export function useShown() {
  const { run, scenario, system, measure } = useWorkspace();
  const { data, error, isPending } = useScenariosOf(run);
  if (!run || !data) return { run, data: undefined, error, isPending: !!run && isPending };
  const yearly = scenario === YEAR && !!data.year;
  const chosen = data.scenarios.find((s) => s.scenario_id === (scenario || data.costliest));
  const about = data.measures[yearly ? "year" : "scenario"];
  return {
    run, data, isPending: false, yearly, chosen,
    error: error ?? (yearly || chosen ? null : new Error(`This run has no scenario ${scenario}.`)),
    id: yearly ? YEAR : (chosen?.scenario_id ?? ""),
    title: yearly ? "An average year" : (chosen?.title ?? scenario),
    loss: (yearly ? data.year : chosen?.loss) ?? {},
    avoided: data.avoided?.[yearly ? YEAR : (chosen?.scenario_id ?? "")] ?? {},
    system: data.systems.includes(system) ? system : data.systems[0]!,
    measures: about,
    measure: about.find((m) => m.id === measure) ?? about.find((m) => m.id === "mean_outage_h")!,
  };
}

/** The run that says what a flood or a fire does: the one on screen, else the newest that simulated it, on the same data
 * if there is one. */
export function useRunOf(hazard: LabObject | null) {
  const { run, data } = useShown();
  const { data: runs, isPending } = useRuns();
  const has = (d: RunScenarios | undefined) => !!hazard && !!d?.scenarios.some((s) => s.scenario_id === hazard.id);
  const here = has(data) && data?.release === hazard?.release;
  const such = here ? [] : (runs ?? []).filter((r) => !r.plan && r.hazards.includes(String(hazard?.properties.hazard)));
  const newest = such.find((r) => r.release === hazard?.release) ?? such[0];
  const other = useScenariosOf(newest?.run_id ?? "");
  const found = here ? data : has(other.data) ? other.data : undefined;
  return { run: here ? run : (found?.run_id ?? ""), release: found?.release ?? "", isPending: !here && (isPending || (!!newest && other.isPending)) };
}

export const useResultsMap = (level: Level) => {
  const { clearance } = useWorkspace();
  const { run, id, system } = useShown();
  return useQuery({
    queryKey: ["results", clearance, run, id, system, level],
    queryFn: async ({ signal }) => ({
      level, key: `${run}/${id}/${system}`,
      ...(await callOp<ResultsMap>("experiments.results_map", { run_id: run, scenario_id: id, system, level }, clearance, signal)),
    }),
    enabled: !!id,
    staleTime: Infinity,
    placeholderData: (previous) => (previous?.key === `${run}/${id}/${system}` ? previous : undefined), // while zooming
  });
};

export const usePlaceResults = (system: string | undefined, commune?: string, enabled = true) => {
  const { clearance } = useWorkspace();
  const { run, id } = useShown();
  return useQuery({
    queryKey: ["places", clearance, run, id, system, commune],
    queryFn: ({ signal }) =>
      callOp<PlaceResults>("experiments.results_by_place",
        { run_id: run, scenario_id: id, system, commune: commune ?? null, limit: 10 }, clearance, signal),
    enabled: enabled && !!id && !!system,
    staleTime: Infinity,
  });
};

export const useFind = (text: string) => {
  const { clearance, release } = useWorkspace();
  const words = text.trim();
  return useQuery({
    queryKey: ["find", clearance, release, words],
    queryFn: ({ signal }) =>
      callOp<{ groups: FindGroup[] }>("objects.find", { query: words, release, per_type: 4 }, clearance, signal),
    enabled: words.length >= 2 && !!release,
    placeholderData: keepPreviousData,
  });
};

export const useQuestions = () => {
  const { clearance } = useWorkspace();
  return useQuery({
    queryKey: ["questions", clearance],
    queryFn: ({ signal }) => callOp<{ questions: Question[] }>("studies.questions", {}, clearance, signal),
  });
};

/** What a new study can be made of, for one question. */
export const useStudyChoices = (question: string) => {
  const { clearance } = useWorkspace();
  return useQuery({
    queryKey: ["study choices", clearance, question],
    queryFn: ({ signal }) =>
      callOp<{ starts: Start[]; methods: Record<string, MethodChoice[]> }>("studies.choices", { question_id: question }, clearance, signal),
    enabled: !!question,
  });
};

/** What the lab says of a study being filled in: what is missing, its name, how long it would take. Asked once typing stops. */
export const useDraft = (draft: StudyDraft | null) => {
  const { clearance } = useWorkspace();
  const now = JSON.stringify(draft);
  const [settled, setSettled] = useState(now);
  useEffect(() => {
    const t = setTimeout(() => setSettled(now), 250);
    return () => clearTimeout(t);
  }, [now]);
  const asked = useQuery({
    queryKey: ["draft", clearance, settled],
    queryFn: ({ signal }) =>
      callOp<{ problem: string; title: string; worlds: number; seconds: number }>("studies.preview", JSON.parse(settled), clearance, signal),
    enabled: settled !== "null",
    placeholderData: keepPreviousData,
  });
  return { ...asked, isFetching: asked.isFetching || settled !== now };
};

export const useMethodChoices = () => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["method choices", clearance, release],
    queryFn: ({ signal }) =>
      callOp<{ needs: { need_id: string; what: string; here: boolean | null }[]; papers: { paper_id: string; short: string; title: string }[] }>(
        "methods.choices", { release }, clearance, signal),
  });
};

export const useStudy = (id: string, scenario: string, system: string) => {
  const { clearance } = useWorkspace();
  return useQuery({
    queryKey: ["study", clearance, id, scenario, system],
    queryFn: ({ signal }) =>
      callOp<Study>("studies.compare", { study_id: id, scenario_id: scenario || null, system }, clearance, signal),
    placeholderData: (previous, previousQuery) => (previousQuery?.queryKey[2] === id ? previous : undefined),
  });
};

export const useAnswer = (study: string, answer: string | null) => {
  const { clearance } = useWorkspace();
  return useQuery({
    queryKey: ["answer", clearance, study, answer],
    queryFn: ({ signal }) => callOp<AnswerContent>("studies.answer", { study_id: study, answer_id: answer }, clearance, signal),
    enabled: !!answer,
  });
};

export const useMethod = (id: string) => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["method", clearance, release, id],
    queryFn: ({ signal }) => callOp<Method>("methods.get", { method_id: id, release }, clearance, signal),
  });
};

export const usePaper = (id: string) =>
  useQuery({
    queryKey: ["paper", id],
    queryFn: ({ signal }) => callOp<Paper>("papers.get", { paper_id: id }, "public", signal),
  });

export const useTilesets = () => {
  const { clearance, release } = useWorkspace();
  return useQuery({
    queryKey: ["tiles", clearance, release],
    queryFn: () => getTilesets(release, clearance),
    enabled: !!release,
    staleTime: Infinity,
  });
};
