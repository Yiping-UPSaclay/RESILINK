// What a person adds from the pages (ADR-0015): studies and methods at once, long computations as jobs that are followed.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { fetchJobs, type Job } from "./api";
import { useWorkspace } from "./store";

export const running = (jobs: Job[] | undefined): Job | undefined => jobs?.find((j) => j.state === "running");

/** The computations of this server, asked again every second while one runs. */
export const useJobs = () =>
  useQuery({
    queryKey: ["jobs"],
    queryFn: fetchJobs,
    refetchInterval: (q) => (running(q.state.data) ? 1000 : false),
    staleTime: 0,
  });

/** Once a computation ends, every page reads the lab again, and an answer brought to the study being read opens. */
export function useRefreshWhenComputed() {
  const { data: jobs } = useJobs();
  const client = useQueryClient();
  const before = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!jobs) return;
    const was = before.current;
    before.current = running(jobs)?.job_id;
    if (!was || was === before.current) return;
    void client.invalidateQueries();
    const ended = jobs.find((j) => j.job_id === was);
    const answer = ended?.state === "done" ? ended.output?.answer_id : undefined;
    const { page, select } = useWorkspace.getState();
    if (answer && page?.type === "study" && page.id === ended!.study_id) select({ type: "result", id: `${ended!.study_id}/${answer}`, release: null });
  }, [jobs, client]);
}

/** "about 5 min": as close as an estimate from earlier runs can be. */
export function about(seconds: number): string {
  if (seconds < 20) return "a few seconds";
  if (seconds < 90) return `about ${Math.ceil(seconds / 10) * 10} s`;
  return `about ${Math.round(seconds / 60)} min`;
}

export const clock = (seconds: number): string =>
  seconds < 60 ? `${Math.floor(seconds)} s` : `${Math.floor(seconds / 60)} min ${String(Math.floor(seconds % 60)).padStart(2, "0")} s`;

/** The text of a file, whatever the spreadsheet that saved it: UTF-8, or the older Western encoding of Excel's plain CSV. */
export function textOf(bytes: ArrayBuffer): string {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}
