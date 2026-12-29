import {
  Button, Callout, Checkbox, Dialog, DialogBody, DialogFooter, FileInput, FormGroup, HTMLSelect, Icon, InputGroup, NumericInput, Radio, RadioGroup,
  SegmentedControl, Spinner, Tag, TextArea, Tooltip,
} from "@blueprintjs/core";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { callOp, startJob } from "./api";
import { about, textOf, useJobs, running } from "./jobs";
import { formatValue } from "./labels";
import { useDraft, useMethodChoices, useQuestions, useStudyChoices } from "./queries";
import { count } from "./results";
import { useWorkspace, type Adding } from "./store";
import { ACTIONS, actionLabel, WAYS, type MethodChoice, type Question, type StudyDraft } from "./studies";

const CLEARED = "internal"; // what adding needs; the lab checks it too

/** A "+": it opens the form for a new study or method, with what the place already says filled in. */
export function Plus({ what, question, cannot = "", large }: { what: "study" | "method"; question?: Question; cannot?: string; large?: boolean }) {
  const { clearance, add } = useWorkspace();
  const why = cannot || (clearance === CLEARED ? "" : "Adding needs the internal clearance (top right)");
  const name = `New ${what}`;
  return (
    <Tooltip content={why || (question ? `${name} for this question` : name)} placement="top" hoverOpenDelay={300}>
      <Button size="small" variant={large ? "outlined" : "minimal"} icon="plus" text={large ? name : undefined} disabled={!!why}
        aria-label={question ? `${name}: ${question.text}` : name} onClick={() => add({ what, question: question?.question_id })} />
    </Tooltip>
  );
}

/** What was added here is not the team's yet: where its file is, and how it is shared. */
export function Mine({ file, what }: { file: string; what: string }) {
  return (
    <Tooltip placement="bottom" content={<>Only on this computer, in the lab's data folder: <code>{file}</code>. To share this {what}, put it in a pull request.</>}>
      <Tag minimal icon="desktop" intent="primary">Added on this computer</Tag>
    </Tooltip>
  );
}

function Form({ title, icon, children, problem, note, action, ready, onSubmit }: {
  title: string; icon: "comparison" | "wrench" | "upload"; children: ReactNode; problem?: string; note?: ReactNode;
  action: string; ready: boolean; onSubmit: () => Promise<void>;
}) {
  const { add } = useWorkspace();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState("");
  const send = async () => {
    setBusy(true);
    setFailed("");
    try {
      await onSubmit();
      add(null);
    } catch (e) {
      setFailed(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <Dialog isOpen title={title} icon={icon} className="form" onClose={() => add(null)} canOutsideClickClose={false}>
      <DialogBody>{children}</DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={() => add(null)} />
        <Button intent="primary" text={action} disabled={!ready} loading={busy} onClick={() => void send()} />
      </>}>
        <span className={failed || problem ? "form-problem" : "quiet"} role="status">{failed || problem || note}</span>
      </DialogFooter>
    </Dialog>
  );
}

/** Things to tick, all of them in sight, with a box to find one when they are many. */
function Ticks({ items, chosen, onChange, what }: { items: { id: string; title: string }[]; chosen: string[]; onChange: (ids: string[]) => void; what: string }) {
  const [words, setWords] = useState("");
  const wanted = words.toLowerCase().split(/\s+/).filter(Boolean);
  const listed = items.filter((i) => wanted.every((w) => i.title.toLowerCase().includes(w)));
  const on = new Set(chosen);
  const set = (ids: string[], yes: boolean) => onChange(items.map((i) => i.id).filter((id) => (ids.includes(id) ? yes : on.has(id))));
  const shown = listed.map((i) => i.id);
  return (
    <div className="ticks">
      <div className="ticks-head">
        <span className="quiet">{count(on.size)} of {count(items.length)} chosen</span>
        {wanted.length > 0 && <button type="button" className="link" onClick={() => onChange(shown)}>Only these</button>}
        <button type="button" className="link" onClick={() => set(shown, true)}>{wanted.length ? "Add these" : "All"}</button>
        <button type="button" className="link" onClick={() => set(shown, false)}>{wanted.length ? "Leave these out" : "None"}</button>
        {items.length > 12 && <InputGroup size="small" leftIcon="search" placeholder={`Find ${what}`} aria-label={`Find ${what}`} value={words} onChange={(e) => setWords(e.target.value)} />}
      </div>
      <div className="ticks-list">
        {listed.map((i) => <Checkbox key={i.id} checked={on.has(i.id)} label={i.title} onChange={(e) => set([i.id], e.currentTarget.checked)} />)}
        {!listed.length && <p className="quiet">None with these words.</p>}
      </div>
    </div>
  );
}

function MethodTick({ m, chosen, onChange }: { m: MethodChoice; chosen: boolean; onChange: (yes: boolean) => void }) {
  return (
    <div className="method-tick">
      <Checkbox checked={chosen} disabled={!m.can} onChange={(e) => onChange(e.currentTarget.checked)}>
        {m.title} <Tag minimal intent={m.can ? "success" : "none"}>{WAYS[m.way].label}</Tag>
      </Checkbox>
      {m.why && <span className="quiet">{m.why}</span>}
    </div>
  );
}

const question = (questions: Question[], value: string, set: (id: string) => void, allowed: (q: Question) => boolean) => (
  <FormGroup label="Question" labelFor="add-question">
    <HTMLSelect id="add-question" fill value={value} onChange={(e) => set(e.currentTarget.value)}
      options={[{ value: "", label: "Choose a question", disabled: true }, ...questions.map((q) => ({ value: q.question_id, label: q.text, disabled: !allowed(q) }))]} />
  </FormGroup>
);

function NewStudy({ asked }: { asked: Adding }) {
  const { release, clearance, select } = useWorkspace();
  const client = useQueryClient();
  const { data: board } = useQuestions();
  const [questionId, setQuestion] = useState(asked.question ?? "");
  const { data: choices, error } = useStudyChoices(questionId);
  const [where, setWhere] = useState("");
  const [hazard, setHazard] = useState("");
  const [from, setFrom] = useState("");
  const [scenarios, setScenarios] = useState<string[] | null>(null); // null: as the simulation has them
  const [actions, setActions] = useState<string[] | null>(null);
  const [most, setMost] = useState(10);
  const [methods, setMethods] = useState<string[] | null>(null); // null: every one the lab can compute
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");

  const q = board?.questions.find((x) => x.question_id === questionId);
  const starts = choices?.starts ?? [];
  const releases = [...new Map(starts.map((s) => [s.release, s.territory]))].reverse(); // the latest data first
  const place = where || (releases.some(([r]) => r === release) ? release : releases[0]?.[0]) || "";
  const here = starts.filter((s) => s.release === place);
  const hazards = [...new Set(here.map((s) => s.hazard))];
  const kind = hazards.includes(hazard) ? hazard : hazards[0];
  const alike = here.filter((s) => s.hazard === kind);
  const start = alike.find((s) => s.study_id === from) ?? alike[0];
  const chosen = scenarios ?? start?.chosen ?? [];
  const answers = (choices?.methods[place] ?? []).filter((m) => m.way !== "simulation");
  const computed = methods ?? answers.filter((m) => m.can).map((m) => m.method_id);
  const may = actions ?? q?.actions ?? [];
  const elsewhere = () => {
    setScenarios(null);
    setMethods(null);
    setFrom("");
  };
  const none = start && start.scenarios.length > 0 && !chosen.length;
  const plans = !!q?.actions.length;
  const draft: StudyDraft | null = q && start && !none && (!plans || may.length > 0) ? {
    question_id: q.question_id, start_from: start.study_id, scenarios: start.scenarios.length ? chosen : [], actions: plans ? may : [],
    max_actions: plans ? most : null, methods: computed, title, about: note } : null;
  const { data: seen, isFetching } = useDraft(draft);
  const problem = none ? "Choose at least one disaster." : plans && !may.length ? "Say what a plan may do." : seen?.problem;
  return (
    <Form title="New study" icon="comparison" action="Add study" ready={!!draft && !!seen && !seen.problem && !isFetching} problem={problem}
      note={!draft ? "" : !seen ? <Spinner size={14} /> : seen.worlds ? <>Then computing takes {about(seen.seconds)} on this computer ({count(seen.worlds)} simulated worlds).</> : "Everything it needs is already computed."}
      onSubmit={async () => {
        const made = await callOp<{ study_id: string }>("studies.create", draft, clearance);
        await client.invalidateQueries();
        select({ type: "study", id: made.study_id, release: null });
      }}>
      {error && <Callout compact intent="warning">{error.message}</Callout>}
      {question(board?.questions ?? [], questionId, (id) => {
        setQuestion(id);
        setActions(null);
        setMethods(null);
      }, (x) => !x.cannot)}
      {q && choices && start && (
        <>
          <FormGroup label="Territory" labelFor="add-place">
            <HTMLSelect id="add-place" fill value={place} onChange={(e) => {
              setWhere(e.currentTarget.value);
              elsewhere();
            }} options={releases.map(([r, territory]) => ({ value: r, label: `${territory} (${r})` }))} />
          </FormGroup>
          <FormGroup label="Disasters" helperText="Every answer meets the same ones. An average year counts only those chosen.">
            {hazards.length > 1 && <SegmentedControl size="small" className="hazards" aria-label="Kind of disaster" value={kind} onValueChange={(v) => {
              setHazard(v);
              elsewhere();
            }} options={hazards.map((h) => ({ value: h, label: formatValue("hazard", h) }))} />}
            {alike.length > 1 && <HTMLSelect fill aria-label="Simulation" value={start.study_id} onChange={(e) => {
              elsewhere();
              setFrom(e.currentTarget.value);
            }} options={alike.map((s) => ({ value: s.study_id, label: `Simulated as in “${s.title}”` }))} />}
            {start.scenarios.length > 0 && <Ticks key={start.study_id} items={start.scenarios.map((s) => ({ id: s.scenario_id, title: s.title }))} chosen={chosen} onChange={setScenarios} what={kind === "wildfire" ? "a fire" : "a flood"} />}
          </FormGroup>
          {plans && (
            <FormGroup label="A plan may" className="plan-limits">
              {q.actions.map((a) => <Checkbox key={a} inline checked={may.includes(a)} label={actionLabel(a)} title={ACTIONS[a]?.may}
                onChange={(e) => setActions(e.currentTarget.checked ? [...may, a] : may.filter((x) => x !== a))} />)}
              <label className="at-most">with at most <NumericInput aria-label="Most actions" value={most} min={1} max={100000} minorStepSize={null} clampValueOnBlur
                size="small" onValueChange={(v) => setMost(Math.max(1, Math.round(v || 1)))} /> actions</label>
            </FormGroup>
          )}
          <FormGroup label={plans ? "Compare with doing nothing" : "Answers"}>
            {!plans && <p className="quiet">The lab simulates who loses service in these disasters.</p>}
            {answers.map((m) => <MethodTick key={m.method_id} m={m} chosen={computed.includes(m.method_id)}
              onChange={(yes) => setMethods(yes ? [...computed, m.method_id] : computed.filter((x) => x !== m.method_id))} />)}
            {!answers.length && questionId !== "who_loses_service" && <p className="quiet">No method of the lab answers this question yet. Results from any program can be added as a file.</p>}
          </FormGroup>
          <FormGroup label="Name" labelFor="add-title">
            <InputGroup id="add-title" value={title} maxLength={140} placeholder={seen?.title} onChange={(e) => setTitle(e.target.value)} />
          </FormGroup>
          <FormGroup label="Note" labelInfo="(optional)" labelFor="add-note">
            <TextArea id="add-note" fill autoResize value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
          </FormGroup>
        </>
      )}
      {q && !choices && !error && <Spinner size={24} />}
    </Form>
  );
}

const NEW = "new";

function NewMethod({ asked }: { asked: Adding }) {
  const { release, clearance, select } = useWorkspace();
  const client = useQueryClient();
  const { data: board } = useQuestions();
  const { data: choices, error } = useMethodChoices();
  const [questionId, setQuestion] = useState(asked.question ?? "");
  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [gives, setGives] = useState<string>("");
  const [paper, setPaper] = useState("");
  const [cited, setCited] = useState({ title: "", authors: "", year: "", journal: "", doi: "" });
  const [needs, setNeeds] = useState<string[]>([]);
  const [others, setOthers] = useState("");
  const [leaves, setLeaves] = useState("");
  const q = board?.questions.find((x) => x.question_id === questionId);
  const given = q && !q.gives.includes(gives) ? q.gives[0]! : gives;
  const year = Number(cited.year);
  const problem = !q ? "" : title.trim().length < 3 ? "Give the method a name." : summary.trim().length < 10 ? "Say what it does, in a sentence."
    : paper === NEW && (cited.title.trim().length < 5 || !cited.authors.trim() || !(year >= 1900 && year <= 2100)) ? "A paper needs its title, its authors and its year." : "";
  const field = (key: keyof typeof cited, label: string, placeholder = "") => (
    <FormGroup label={label} labelFor={`paper-${key}`} key={key}>
      <InputGroup id={`paper-${key}`} value={cited[key]} placeholder={placeholder} onChange={(e) => setCited({ ...cited, [key]: e.target.value })} />
    </FormGroup>
  );
  return (
    <Form title="New method" icon="wrench" action="Add method" ready={!!q && !problem} problem={title || summary ? problem : ""}
      note="It starts as experimental. Its answers come as files; its code is installed through a pull request."
      onSubmit={async () => {
        const made = await callOp<{ method_id: string }>("methods.create", {
          title, summary, questions: [questionId], gives: given, needs, simplifies: leaves,
          other_needs: others.split(/\n/).map((x) => x.trim()).filter(Boolean), paper_id: paper && paper !== NEW ? paper : null,
          paper: paper === NEW ? { title: cited.title, authors: cited.authors.split(/[,;\n]/), year, journal: cited.journal, doi: cited.doi } : null,
        }, clearance);
        await client.invalidateQueries();
        select({ type: "method", id: made.method_id, release: null });
      }}>
      {error && <Callout compact intent="warning">{error.message}</Callout>}
      {question(board?.questions ?? [], questionId, setQuestion, () => true)}
      <FormGroup label="Name" labelFor="add-title"><InputGroup id="add-title" value={title} maxLength={140} onChange={(e) => setTitle(e.target.value)} /></FormGroup>
      <FormGroup label="What it does" labelFor="add-summary">
        <TextArea id="add-summary" fill autoResize value={summary} maxLength={1500} onChange={(e) => setSummary(e.target.value)} />
      </FormGroup>
      {q && q.gives.length > 1 && (
        <RadioGroup inline label="It gives" selectedValue={given} onChange={(e) => setGives(e.currentTarget.value)}>
          <Radio value="plan" label="A plan: what to do" /><Radio value="finding" label="A finding: what explains" />
        </RadioGroup>
      )}
      <FormGroup label="Paper" labelFor="add-paper">
        <HTMLSelect id="add-paper" fill value={paper} onChange={(e) => setPaper(e.currentTarget.value)}
          options={[{ value: "", label: "None yet" }, { value: NEW, label: "A paper the lab does not have…" },
            ...(choices?.papers ?? []).map((p) => ({ value: p.paper_id, label: `${p.short}: ${p.title}` }))]} />
      </FormGroup>
      {paper === NEW && <div className="cited">{field("title", "Title")}{field("authors", "Authors", "Andrea Bellè, Zhiguo Zeng")}{field("year", "Year")}{field("journal", "Journal")}{field("doi", "DOI", "10.1016/j.ress.2021.108091")}</div>}
      <FormGroup label="Data it needs" helperText={<>A cross marks what <b>{release}</b> does not have.</>}>
        <div className="ticks"><div className="ticks-list">
          {choices?.needs.map((n) => (
            <Checkbox key={n.need_id} checked={needs.includes(n.need_id)} onChange={(e) => setNeeds(e.currentTarget.checked ? [...needs, n.need_id] : needs.filter((x) => x !== n.need_id))}>
              {n.what} <Icon icon={n.here ? "tick-circle" : "cross-circle"} intent={n.here ? "success" : "warning"} size={13} title={n.here ? "The territory has it" : "Missing here"} />
            </Checkbox>
          ))}
        </div></div>
      </FormGroup>
      <FormGroup label="Other data" labelInfo="(optional, one a line)" labelFor="add-others">
        <TextArea id="add-others" fill autoResize value={others} onChange={(e) => setOthers(e.target.value)} />
      </FormGroup>
      <FormGroup label="What it leaves out" labelInfo="(optional)" labelFor="add-leaves">
        <TextArea id="add-leaves" fill autoResize value={leaves} maxLength={1000} onChange={(e) => setLeaves(e.target.value)} />
      </FormGroup>
    </Form>
  );
}

function NewAnswer({ asked }: { asked: Adding }) {
  const { clearance } = useWorkspace();
  const client = useQueryClient();
  const { data: board } = useQuestions();
  const { data: jobs } = useJobs();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [method, setMethod] = useState("by_hand");
  const [values, setValues] = useState("");
  const [unit, setUnit] = useState("");
  const q = board?.questions.find((x) => x.studies.some((s) => s.study_id === asked.study));
  const plan = !!q?.actions.length;
  const empty = useMemo(() => URL.createObjectURL(new Blob(["action,asset,hours\n"], { type: "text/csv" })), []);
  useEffect(() => () => URL.revokeObjectURL(empty), [empty]);
  const busy = !!running(jobs);
  return (
    <Form title="Add an answer" icon="upload" action="Add answer" ready={!!file && !busy} problem={busy ? "The lab is computing: wait until it has finished, or stop it." : ""}
      note={plan ? "It is checked, then simulated on the study's disasters." : "It is checked, then kept with the study."}
      onSubmit={async () => {
        await startJob("studies.add_answer", { study_id: asked.study, file_name: file!.name, text: textOf(await file!.arrayBuffer()), title, method_id: method, value_name: values, unit }, clearance);
        await client.invalidateQueries({ queryKey: ["jobs"] });
      }}>
      <FormGroup label="File" helperText={plan
        ? <>A table saved as CSV, one action a line. <b>action</b>: {q!.actions.map((a) => <code key={a}>{a}</code>).reduce<ReactNode[]>((all, x) => (all.length ? [...all, " or ", x] : [x]), [])}. <b>asset</b>: its identifier, in its panel. <b>hours</b>: for backup power only. <a href={empty} download="plan.csv">Download an empty file</a></>
        : <>A table saved as CSV, with the columns <code>asset, value</code> or <code>commune, value</code> or, for a curve, <code>x, y, series</code>.</>}>
        <FileInput fill text={file?.name ?? "Choose a file…"} hasSelection={!!file} inputProps={{ accept: ".csv,.json,.yaml,.yml,text/csv", "aria-label": "File" }}
          onInputChange={(e) => setFile(e.currentTarget.files?.[0] ?? null)} />
      </FormGroup>
      <FormGroup label="Made with" labelFor="add-method">
        <HTMLSelect id="add-method" fill value={method} onChange={(e) => setMethod(e.currentTarget.value)}
          options={[{ value: "by_hand", label: "Another program, or by hand" }, ...(q?.methods ?? [])
            .filter((m) => m.method_id !== "by_hand" && m.way !== "simulation" && m.way !== "reference")
            .map((m) => ({ value: m.method_id, label: m.paper ? `${m.title} (${m.paper})` : m.title }))]} />
      </FormGroup>
      {!plan && <div className="cited">
        <FormGroup label="What the values are" labelFor="add-values"><InputGroup id="add-values" value={values} placeholder="Share of the demand served" onChange={(e) => setValues(e.target.value)} /></FormGroup>
        <FormGroup label="Unit" labelInfo="(optional)" labelFor="add-unit"><InputGroup id="add-unit" value={unit} onChange={(e) => setUnit(e.target.value)} /></FormGroup>
      </div>}
      <FormGroup label="Name" labelInfo="(optional)" labelFor="add-title">
        <InputGroup id="add-title" value={title} maxLength={140} placeholder={file?.name.replace(/\.[^.]+$/, "").replaceAll("_", " ")} onChange={(e) => setTitle(e.target.value)} />
      </FormGroup>
    </Form>
  );
}

/** The form that is open, if any. */
export function AddForm() {
  const { adding } = useWorkspace();
  if (!adding) return null;
  if (adding.what === "study") return <NewStudy asked={adding} />;
  return adding.what === "method" ? <NewMethod asked={adding} /> : <NewAnswer asked={adding} />;
}
