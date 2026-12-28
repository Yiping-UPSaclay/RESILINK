import { Button, HTMLSelect, Tooltip } from "@blueprintjs/core";
import { Omnibox } from "./Omnibox";
import { useReleases } from "./queries";
import { useWorkspace } from "./store";

export function TopBar({ clearances }: { clearances: string[] }) {
  const { data } = useReleases();
  const { release, setRelease, clearance, setClearance, dark, toggleDark } = useWorkspace();
  const releases = data?.releases.map((r) => r.release_id) ?? [release];
  return (
    <header className="topbar bp6-dark">
      <span className="brand">RESILINK</span>
      <Omnibox />
      <span className="topbar-right">
        <Tooltip content="The data release explored: one version of one territory" placement="bottom">
          <HTMLSelect aria-label="Data release" minimal value={release} onChange={(e) => setRelease(e.target.value)}
            options={releases.includes(release) ? releases : [release, ...releases]} />
        </Tooltip>
        <Tooltip content="What you are cleared to see. Lower it to check what others would see." placement="bottom">
          <HTMLSelect aria-label="Clearance" minimal value={clearance} onChange={(e) => setClearance(e.target.value)}
            options={clearances.map((c) => ({ value: c, label: `Clearance: ${c}` }))} />
        </Tooltip>
        <Button variant="minimal" icon={dark ? "flash" : "moon"} aria-label={dark ? "Light theme" : "Dark theme"}
          onClick={toggleDark} />
      </span>
    </header>
  );
}
