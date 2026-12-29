import { Callout, HTMLTable, Icon, NonIdealState, Spinner, Tag, Tooltip } from "@blueprintjs/core";
import { Mine, Plus } from "./Add";
import { useMethod, usePaper, useQuestions } from "./queries";
import { StudyPage } from "./StudyPage";
import { studyOf, WAYS, WHEN, type Check, type MethodBrief, type Question } from "./studies";
import { useWorkspace } from "./store";
import { TableView } from "./TableView";

const open = (type: string, id: string) => useWorkspace.getState().select({ type, id, release: null });

function MethodLine({ m }: { m: MethodBrief }) {
  return (
    <button className={`method-line${m.way === "planned" ? " planned" : ""}`} onClick={() => open("method", m.method_id)}>
      <span className="row-title">{m.title}</span>
      {m.paper && <span className="quiet">{m.paper}</span>}
      <Tooltip content={WAYS[m.way].about} placement="left"><Tag minimal intent={m.way === "planned" ? "none" : "success"}>{WAYS[m.way].label}</Tag></Tooltip>
    </button>
  );
}

function QuestionCard({ q, alone }: { q: Question; alone?: boolean }) {
  return (
    <section className="question" aria-label={q.text}>
      {alone ? <h1>{q.text}</h1> : <h3><button className="link" onClick={() => open("question", q.question_id)}>{q.text}</button></h3>}
      <p className="quiet">{q.about}</p>
      <h4>Studies <Plus what="study" question={q} cannot={q.cannot} /></h4>
      {q.studies.map((s) => (
        <button key={s.study_id} className="method-line" onClick={() => open("study", s.study_id)}>
          <Icon icon="comparison" size={13} /><span className="row-title">{s.title}</span><span className="quiet">{s.release}</span>
        </button>
      ))}
      {!q.studies.length && <p className="quiet">None yet.</p>}
      <h4>Methods <Plus what="method" question={q} /></h4>
      {q.methods.map((m) => <MethodLine key={m.method_id} m={m} />)}
      {!q.methods.length && <p className="quiet">None yet.</p>}
    </section>
  );
}

/** Where a study starts: the questions, in the order of a crisis. */
function Board({ only }: { only?: string }) {
  const { data, error } = useQuestions();
  if (error) return <NonIdealState icon="warning-sign" title="The questions cannot be read" description={error.message} />;
  if (!data) return <NonIdealState icon={<Spinner />} />;
  const one = only && data.questions.find((q) => q.question_id === only);
  if (one) return <article className="page"><p className="quiet">{WHEN[one.when] ?? one.when}</p><QuestionCard q={one} alone /></article>;
  return (
    <article className="page board">
      <header>
        <h1>What do you want to know?</h1>
        <p>Choose a question. A <b>method</b> answers it, a <b>study</b> asks it on a territory and compares the answers on the same simulated disasters. Add your own with <Icon icon="plus" size={12} title="plus" />.</p>
      </header>
      {[...new Set(data.questions.map((q) => q.when))].map((when) => (
        <section key={when}>
          <h2>{WHEN[when] ?? when}</h2>
          <div className="questions">{data.questions.filter((q) => q.when === when).map((q) => <QuestionCard key={q.question_id} q={q} />)}</div>
        </section>
      ))}
    </article>
  );
}

const STATES = {
  yes: { icon: "tick-circle", intent: "success", label: "Yes" },
  "not yet": { icon: "circle", intent: "none", label: "Not yet" },
  "not applicable": { icon: "disable", intent: "none", label: "Not applicable" },
} as const;

function Checked({ c }: { c: Check }) {
  const s = STATES[c.state];
  return (
    <tr>
      <td><Icon icon={s.icon} intent={s.intent} size={15} /></td>
      <th scope="row">{c.title}</th>
      <td><b>{s.label}.</b> {c.about}{c.events?.map((e) => <button key={e.score_id} className="link tagged" onClick={() => open("benchmark_score", e.score_id)}>Open the check</button>)}</td>
    </tr>
  );
}

function MethodPage({ id }: { id: string }) {
  const { data: m, error } = useMethod(id);
  const release = useWorkspace((s) => s.release);
  if (error) return <NonIdealState icon="warning-sign" title="This method cannot be shown" description={error.message} />;
  if (!m) return <NonIdealState icon={<Spinner />} />;
  return (
    <article className="page">
      <header>
        {m.questions.map((q) => <button key={q.question_id} className="link quiet" onClick={() => open("question", q.question_id)}>{q.text}</button>)}
        <h1>{m.title}</h1>
        <p>{m.summary}</p>
        <Tag minimal intent={m.way === "planned" ? "none" : "success"}>{WAYS[m.way].label}</Tag>{" "}
        {m.version && <Tag minimal>version {m.version}</Tag>}{" "}
        {m.paper && <button className="link tagged" onClick={() => open("paper", m.paper!.paper_id)}>{m.paper.short}</button>}
        {m.file && <Mine file={m.file} what="method" />}
      </header>
      {m.way === "by file" && m.gives && <p>Its answers come as files: open a study of its question, and choose <b>Upload an answer</b>.</p>}
      {m.simplifies && <Callout compact title="What it leaves out" className="note">{m.simplifies}</Callout>}
      <section className="page-section">
        <h2>How far it is validated</h2>
        <HTMLTable compact className="checks"><tbody>{m.validation.map((c) => <Checked key={c.id} c={c} />)}</tbody></HTMLTable>
      </section>
      <section className="page-section">
        <h2>What it needs</h2>
        {!m.needs.length && <p className="quiet">Nothing beyond what the lab always has.</p>}
        {m.needs.length > 0 && (
          <HTMLTable compact className="checks">
            <tbody>
              {m.needs.map((n) => (
                <tr key={n.table + n.what}>
                  <td><Icon icon={n.here ? "tick-circle" : "cross-circle"} intent={n.here ? "success" : "warning"} size={15} /></td>
                  <th scope="row">{n.what}</th>
                  <td>{n.here ? `In ${release}, or given by the lab` : n.table === "costs" ? "To be given by the study" : n.table === "other" ? "The lab does not have this kind of data" : `Missing in ${release}`}</td>
                </tr>
              ))}
            </tbody>
          </HTMLTable>
        )}
        {m.needs_from && <p className="quiet">{m.needs_from}</p>}
      </section>
      {m.assumptions.length > 0 && (
        <section className="page-section">
          <h2>What it assumes</h2>
          <p>{m.assumptions.map((a) => <button key={a} className="link tagged" onClick={() => open("assumption", a)}>{a}</button>)}</p>
        </section>
      )}
      <section className="page-section">
        <h2>Studies using it</h2>
        {!m.studies.length && <p className="quiet">None yet.</p>}
        {m.studies.map((s) => (
          <button key={s.study_id} className="method-line" onClick={() => open("study", s.study_id)}>
            <Icon icon="comparison" size={13} /><span className="row-title">{s.title}</span><span className="quiet">{s.release}</span>
          </button>
        ))}
      </section>
    </article>
  );
}

const BECOMES: Record<string, string> = {
  system: "A system in the lab", links: "A source of links between systems", model: "A model inside the simulation",
  method: "A method", parameters: "Values for the lab's models",
};

function PaperPage({ id }: { id: string }) {
  const { data: p, error } = usePaper(id);
  if (error) return <NonIdealState icon="warning-sign" title="This paper cannot be shown" description={error.message} />;
  if (!p) return <NonIdealState icon={<Spinner />} />;
  return (
    <article className="page">
      <header>
        <p className="quiet">{p.journal && `${p.journal}, `}{p.year}</p>
        <h1>{p.title}</h1>
        <p>{p.authors.join(", ")}</p>
        {p.doi_url && <a href={p.doi_url} target="_blank" rel="noreferrer">Publisher's page</a>}
        {p.hal_url && <> · <a href={p.hal_url} target="_blank" rel="noreferrer">Open version (HAL)</a></>}
      </header>
      <p>{p.summary}</p>
      <section className="page-section">
        <h2>What the lab takes from it</h2>
        <p className="quiet">Its method, applied to the lab's own territories; not its case study.</p>
        <HTMLTable compact className="content">
          <thead><tr><th>It brings</th><th>It becomes</th><th>State</th></tr></thead>
          <tbody>
            {p.parts.map((x) => (
              <tr key={x.brings}>
                <td>{x.method_id ? <button className="link" onClick={() => open("method", x.method_id!)}>{x.brings}</button> : x.brings}</td>
                <td>{BECOMES[x.becomes] ?? x.becomes}</td>
                <td><Tag minimal intent={x.status === "planned" ? "none" : "success"}>{x.status === "planned" ? `Planned${x.step && `, step ${x.step}`}` : "In the lab"}</Tag></td>
              </tr>
            ))}
          </tbody>
        </HTMLTable>
        {p.read === "not read" && <p className="quiet">Added on this computer with its method. Nobody has listed yet what else it brings.</p>}
        {p.read !== "full text" && p.read !== "not read" && <p className="quiet">Read so far: its {p.read} only. This list will change with the full text.</p>}
      </section>
    </article>
  );
}

/** The middle of the screen when what is open is not on a map: a study, a method, a paper, a question. */
export function PageView() {
  const { page, type } = useWorkspace();
  if (!page) return type === "paper" ? <TableView /> : <div className="page-view"><Board /></div>;
  const { study, answer } = studyOf(page);
  return (
    <div className="page-view" key={page.type + study}>
      {(page.type === "study" || page.type === "result") && <StudyPage id={study} answer={answer} />}
      {page.type === "method" && <MethodPage id={page.id} />}
      {page.type === "paper" && <PaperPage id={page.id} />}
      {page.type === "question" && <Board only={page.id} />}
    </div>
  );
}
