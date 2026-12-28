import { Button, Classes, HTMLTable, Icon, Menu, MenuDivider, MenuItem, PopoverNext, Section, SectionCard, Spinner, Tag } from "@blueprintjs/core";
import type { DependencySource } from "./api";
import { formatValue } from "./labels";
import { useComparison, useSources } from "./queries";
import { useWorkspace } from "./store";

const GROUPS: { title: string; has: (s: DependencySource) => boolean }[] = [
  { title: "Rules and files", has: (s) => s.kind !== "model" && s.kind !== "run" },
  { title: "Models", has: (s) => s.kind === "model" },
];

/** The source in use: the one chosen, else the lab's default. */
export function useSourceInUse(): DependencySource | undefined {
  const { links } = useWorkspace();
  const { data } = useSources();
  return data?.sources.find((s) => (links ? s.id === links : s.default));
}

/** Where the links between systems come from. Every panel follows the choice. */
export function LinksFrom() {
  const { links, setLinks } = useWorkspace();
  const { data } = useSources();
  const now = useSourceInUse();
  const sources = data?.sources ?? [];
  const runs = sources.filter((s) => s.kind === "run");
  const item = (s: DependencySource) => (
    <MenuItem key={s.id} roleStructure="listoption" selected={s === now} disabled={!!s.problem} multiline
      text={<>
        <span className="source-title">{s.title}</span>
        <span className="source-about">{s.problem ? `Cannot be used: ${s.problem}` : s.description}</span>
      </>}
      labelElement={s.tier === "public" ? undefined : <Tag minimal intent="warning">{s.tier}</Tag>}
      onClick={() => setLinks(s.default ? "" : s.id)} />
  );
  return (
    <PopoverNext placement="bottom-end" content={
      <Menu className="links-menu" aria-label="Where the links come from" role="listbox">
        {GROUPS.map((g) => {
          const found = sources.filter(g.has);
          return found.length > 0 && <li key={g.title}><ul className="plain"><MenuDivider title={g.title} />{found.map(item)}</ul></li>;
        })}
        {runs.length > 0 && (
          <>
            <MenuDivider title="Past runs" />
            <MenuItem icon="play" text="As a run used them" popoverProps={{ popoverClassName: "runs-menu" }}>{runs.map(item)}</MenuItem>
          </>
        )}
        <MenuDivider />
        <li className="quiet pad">
          Add your own rules file or list of links with <code className={Classes.CODE}>resilink dependencies import</code>
          {data && data.hidden > 0 && <>. {data.hidden} more {data.hidden > 1 ? "need" : "needs"} a higher clearance.</>}
        </li>
      </Menu>
    }>
      <Button size="small" variant="minimal" icon="flow-branch" endIcon="caret-down" intent={links ? "primary" : "none"}
        text={<>Links from: <b>{now?.title ?? (links || "…")}</b></>} />
    </PopoverNext>
  );
}

const number = (n: number) => formatValue("count", n) || "0";

/** How a source differs from the approved one: counted by the lab (network.compare_dependencies). */
export function Difference({ id }: { id: string }) {
  const { data, error } = useComparison(id);
  const rows = data && ([
    ["The same", data.total.same],
    ["With another probability", data.total.changed],
    ["Only here", data.total.only_b],
    ["Only among the approved", data.total.only_a],
    ["Assets with another most likely support", data.other_first_choice],
  ] as const);
  return (
    <Section compact collapsible title="Compared with the approved links" icon="comparison">
      <SectionCard padded={false}>
        {error && <p className="quiet pad">{error.message}</p>}
        {!data && !error && <Spinner size={16} className="pad" />}
        {rows && (
          <HTMLTable compact className="properties difference">
            <tbody>{rows.map(([what, n]) => <tr key={what}><th scope="row">{what}</th><td>{number(n)}</td></tr>)}</tbody>
          </HTMLTable>
        )}
      </SectionCard>
    </Section>
  );
}

/** Marks a link somebody stated, among those inferred from distance. */
export const Known = () => <Icon icon="endorsed" size={12} className="known" title="Stated by a document or a file, not estimated" />;
