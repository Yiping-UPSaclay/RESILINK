import { Button, NonIdealState, SegmentedControl, Spinner } from "@blueprintjs/core";
import { useEffect } from "react";
import { AddForm } from "./Add";
import { Group, Panel, Separator } from "react-resizable-panels";
import { Explorer } from "./Explorer";
import { GraphView } from "./GraphView";
import { useRefreshWhenComputed } from "./jobs";
import { LinksFrom } from "./LinksFrom";
import { MapView } from "./MapView";
import { ObjectPanel } from "./ObjectPanel";
import { PageView } from "./Pages";
import { useSession } from "./queries";
import { Rail } from "./Rail";
import { ScenarioBar } from "./ScenarioBar";
import { PAGES } from "./studies";
import { fromHash, toHash, useWorkspace, type View } from "./store";
import { TableView } from "./TableView";
import { TopBar } from "./TopBar";

/** The page's address follows the workspace, and the workspace follows the address (links, reload). */
function useAddress(firstRelease: string | null | undefined) {
  useEffect(() => {
    if (!firstRelease) return;
    const { go } = useWorkspace.getState();
    go({ release: firstRelease, ...fromHash(location.hash) });
    const write = () => history.replaceState(null, "", toHash(useWorkspace.getState()));
    write();
    const stop = useWorkspace.subscribe(write);
    const read = () => go({ filters: {}, query: "", selected: null, page: null, view: "map", links: "", run: "", scenario: "", ...fromHash(location.hash) });
    addEventListener("hashchange", read);
    return () => {
      stop();
      removeEventListener("hashchange", read);
    };
  }, [firstRelease]);
}

export function App() {
  const { data: session, error, refetch } = useSession();
  const { dark, release, view, page, setView } = useWorkspace();
  useAddress(session?.release);
  useRefreshWhenComputed();
  useEffect(() => {
    document.body.classList.toggle("bp6-dark", dark); // menus and dialogs open on the body
  }, [dark]);

  if (error)
    return (
      <NonIdealState
        icon="offline"
        title="The lab is not answering"
        description="Start it with: uv run resilink-web"
        action={<Button text="Try again" intent="primary" onClick={() => void refetch()} />}
      />
    );
  if (session && !session.release)
    return <NonIdealState icon="box" title="No data release yet" description="Build one, or run: uv run resilink demo" />;
  if (!session || !release) return <NonIdealState icon={<Spinner />} title="Opening the lab" />;
  return (
    <div className="workspace">
      <TopBar clearances={session.clearances} />
      <div className="body">
        <Rail />
        <Group orientation="horizontal" className="panels">
          <Panel id="explorer" defaultSize="21%" minSize="240px" maxSize="40%">
            <Explorer />
          </Panel>
          <Separator className="separator" />
          <Panel id="stage" minSize="30%">
            <main className="stage">
              <div className="stage-bar">
                <SegmentedControl
                  size="small"
                  aria-label="View"
                  value={view}
                  onValueChange={(v) => setView(v as View)}
                  options={[
                    { label: page ? PAGES[page.type]!.label : "Questions", value: "page", icon: page ? PAGES[page.type]!.icon : "help" },
                    { label: "Map", value: "map", icon: "map" },
                    { label: "Graph", value: "graph", icon: "graph" },
                    { label: "Table", value: "table", icon: "th" },
                  ]}
                />
                <span className="grow" />
                {view !== "page" && <LinksFrom />}
              </div>
              <div className="stage-view">
                {/* the map stays alive behind the other views: coming back does not load it again */}
                <div className={view === "map" ? "layer" : "layer away"}>
                  <MapView basemap={session.basemap} />
                </div>
                {view === "page" && <PageView />}
                {view === "graph" && <GraphView />}
                {view === "table" && <TableView />}
              </div>
              {view !== "page" && <ScenarioBar />}
            </main>
          </Panel>
          <Separator className="separator" />
          <Panel id="object" defaultSize="25%" minSize="280px" maxSize="45%">
            <ObjectPanel />
          </Panel>
        </Group>
      </div>
      <AddForm />
    </div>
  );
}
