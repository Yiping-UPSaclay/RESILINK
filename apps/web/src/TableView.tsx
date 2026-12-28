import { Button, HTMLTable, NonIdealState, Spinner } from "@blueprintjs/core";
import { formatValue, inOrder, propertyLabel } from "./labels";
import { useObjectSet, useOntology } from "./queries";
import { refKey, sameRef, useWorkspace } from "./store";

export function TableView() {
  const { selected, hovered, select, hover } = useWorkspace();
  const { data: onto } = useOntology();
  const set = useObjectSet();
  const first = set.data?.pages[0];
  const objects = set.data?.pages.flatMap((p) => p.objects) ?? [];
  if (set.isPending && !set.error) return <NonIdealState icon={<Spinner />} />;
  if (!first?.total) return <NonIdealState icon="th" title={set.error?.message ?? "Nothing matches"} />;
  const columns = inOrder(first.objects[0]?.summary ?? {}, onto, first.objects[0]?.type ?? "").map(([c]) => c)
    .filter((c) => objects.some((o) => o.summary[c] !== null));
  return (
    <div className="table-view">
      <HTMLTable compact interactive className="objects-table">
        <thead>
          <tr>
            <th>Name</th>
            {columns.map((c) => <th key={c}>{propertyLabel(c)}</th>)}
          </tr>
        </thead>
        <tbody>
          {objects.map((o) => (
            <tr key={refKey(o)} className={`${sameRef(o, selected) ? "selected" : ""}${sameRef(o, hovered) ? " hovered" : ""}`}
              tabIndex={0} onClick={() => select({ type: o.type, id: o.id, release: o.release })}
              onKeyDown={(e) => e.key === "Enter" && select({ type: o.type, id: o.id, release: o.release })}
              onMouseEnter={() => hover({ type: o.type, id: o.id, release: o.release })} onMouseLeave={() => hover(null)}>
              <td className="strong">{o.title}</td>
              {columns.map((c) => (
                <td key={c} className={typeof o.summary[c] === "number" ? "num" : ""}>
                  {formatValue(c, o.summary[c], onto?.class_labels)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </HTMLTable>
      <footer className="table-foot">
        <span className="quiet">{objects.length.toLocaleString("en-GB")} of {first.total.toLocaleString("en-GB")}</span>
        {set.hasNextPage && (
          <Button size="small" text="Show more" loading={set.isFetchingNextPage} onClick={() => void set.fetchNextPage()} />
        )}
      </footer>
    </div>
  );
}
