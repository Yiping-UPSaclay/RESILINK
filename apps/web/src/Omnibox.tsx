import { Icon, InputGroup, Spinner, Tag } from "@blueprintjs/core";
import { useEffect, useRef, useState } from "react";
import type { Brief } from "./api";
import { formatValue, typeInfo } from "./labels";
import { useFind, useOntology } from "./queries";
import { useWorkspace } from "./store";

function useSettled(text: string, ms = 180): string {
  const [settled, setSettled] = useState(text);
  useEffect(() => {
    const t = setTimeout(() => setSettled(text), ms);
    return () => clearTimeout(t);
  }, [text, ms]);
  return settled;
}

/** Search across every kind of object. "/" or Ctrl+K from anywhere, arrows and Enter to open. */
export function Omnibox() {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const words = useSettled(text);
  const { data, isFetching, error } = useFind(words);
  const { data: onto } = useOntology();
  const { select, explore, setView } = useWorkspace();
  const groups = words.trim().length >= 2 ? (data?.groups ?? []) : [];
  const flat = groups.flatMap((g) => g.objects);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const typing = e.target instanceof HTMLElement && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
      if ((e.key === "k" && (e.ctrlKey || e.metaKey)) || (e.key === "/" && !typing)) {
        e.preventDefault();
        input.current?.focus();
        input.current?.select();
      }
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, []);
  useEffect(() => setAt(0), [words]);

  const choose = (o: Brief) => {
    select({ type: o.type, id: o.id, release: o.release });
    setOpen(false);
    input.current?.blur();
  };
  let index = -1;
  return (
    <div className="omnibox" onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setOpen(false)}>
      <InputGroup inputRef={input} leftIcon="search" placeholder="Search anything: a place, a site, a run, a document"
        value={text} fill role="combobox" aria-expanded={open && groups.length > 0} aria-controls="omnibox-results"
        aria-label="Search the lab" aria-activedescendant={open && flat[at] ? `omnibox-${at}` : undefined}
        rightElement={isFetching && words.length >= 2 ? <Spinner size={14} className="omnibox-side" /> :
          <kbd className="omnibox-side bp6-key">/</kbd>}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setText(e.target.value);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") setAt((i) => Math.min(i + 1, flat.length - 1));
          else if (e.key === "ArrowUp") setAt((i) => Math.max(i - 1, 0));
          else if (e.key === "Enter" && flat[at]) choose(flat[at]);
          else if (e.key === "Escape") setOpen(false);
          else return;
          e.preventDefault();
        }} />
      {open && words.trim().length >= 2 && (
        <div className={`omnibox-results bp6-elevation-3${useWorkspace.getState().dark ? " bp6-dark" : ""}`}
          id="omnibox-results" role="listbox">
          {error && <p className="quiet pad">{error.message}</p>}
          {!error && !groups.length && !isFetching && <p className="quiet pad">Nothing matches “{words.trim()}”.</p>}
          {groups.map((g) => (
            <section key={g.type}>
              <header>
                <span>{typeInfo(g.type).plural}</span>
                {g.total > g.objects.length && (
                  <button className="link" onMouseDown={(e) => e.preventDefault()}
                    onClick={() => {
                      explore({ type: g.type, query: words.trim(), filters: {} });
                      setView("table");
                      setOpen(false);
                    }}>
                    Explore all {g.total.toLocaleString("en-GB")}
                  </button>
                )}
              </header>
              {g.objects.map((o) => {
                index += 1;
                const i = index;
                return (
                  <button key={`${o.type}${o.id}`} id={`omnibox-${i}`} role="option" aria-selected={i === at}
                    className={i === at ? "hit active" : "hit"} onMouseEnter={() => setAt(i)}
                    onMouseDown={(e) => e.preventDefault()} onClick={() => choose(o)}>
                    <Icon icon={typeInfo(o.type).icon} size={14} color={typeInfo(o.type).color} />
                    <span className="hit-title">{o.title}</span>
                    <Tag minimal>
                      {formatValue("class", o.summary.class, onto?.class_labels) || g.label}
                    </Tag>
                  </button>
                );
              })}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
