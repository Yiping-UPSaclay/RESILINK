import { Icon, Tooltip } from "@blueprintjs/core";
import { Fragment } from "react";
import { TYPES, typeInfo, type Family } from "./labels";
import { useOntology } from "./queries";
import { useWorkspace } from "./store";

const FAMILIES: Family[] = ["infrastructure", "analyse", "knowledge", "data"];

/** The kinds of objects the lab knows, one click each. */
export function Rail() {
  const { data: onto } = useOntology();
  const { type, explore } = useWorkspace();
  const known = onto?.types ?? [];
  const order = Object.keys(TYPES);
  return (
    <nav className="rail" aria-label="Kinds of objects">
      {FAMILIES.map((family) => (
        <Fragment key={family}>
          {known
            .filter((t) => typeInfo(t.id).family === family && !typeInfo(t.id).inside)
            .sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id))
            .map((t) => (
              <Tooltip key={t.id} content={t.description} placement="right" hoverOpenDelay={600} className="rail-item">
                <button className={t.id === type ? "rail-button active" : "rail-button"} aria-pressed={t.id === type}
                  onClick={() => explore({ type: t.id })}>
                  <Icon icon={typeInfo(t.id).icon} size={18} />
                  <span>{typeInfo(t.id).plural}</span>
                </button>
              </Tooltip>
            ))}
          <hr />
        </Fragment>
      ))}
    </nav>
  );
}
