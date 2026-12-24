// Overview (the home page): active alerts, Docker VM tiles, Top-5 app breakdown, the Traffic tiles,
// VM history charts (Total or By app) and the sortable app list.
// The backend gives all values, labels, rankings and sorting.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router";

import { sortedOverviewQuery, sparklinesQuery, vmHistoryQuery } from "@/api/queries";
import type {
  GroupUsage,
  HistoryView,
  Overview,
  OverviewSort,
  Sparkline as SparklineData,
  TrafficOverview,
  VmOut,
} from "@/api/types";
import { ActiveAlertsBanner } from "@/components/metrics/ActiveAlertsBanner";
import { AppGroup } from "@/components/containers/AppGroup";
import { StateLabel } from "@/components/containers/badges";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { HistoryCharts } from "@/components/metrics/MetricChart";
import { MetricsHelp } from "@/components/metrics/MetricsHelp";
import { NoContainers } from "@/components/containers/NoContainers";
import { QueryPending } from "@/components/ui/QueryPending";
import { ResourceBreakdown } from "@/components/metrics/ResourceBreakdown";
import { Section } from "@/components/ui/Section";
import { buttonClass } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { UsageCell } from "@/components/metrics/Usage";
import { useCollapsed } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";
import { containerPath } from "@/lib/paths";
import { useStoredState } from "@/lib/storage";
import { busyFade, cn } from "@/lib/utils";

const parseSort = (raw: string | null): OverviewSort => (raw === "cpu" || raw === "memory" ? raw : "name");
const parseView = (raw: string | null): HistoryView => (raw === "by_app" ? "by_app" : "total");

export function OverviewPage() {
  usePageTitle("Overview");
  const [sort, setSort] = useStoredState("wt.overviewSort", parseSort);
  const [view, setView] = useStoredState("wt.vmChartView", parseView);
  // A sort change keeps the old data on the screen until the new order comes. The page
  // does not get shorter, so the scroll position stays.
  const { data, error, isPlaceholderData } = useQuery({ ...sortedOverviewQuery(sort), placeholderData: keepPreviousData });

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-1">
        <h1 className="text-xl font-semibold">Overview</h1>
        <MetricsHelp />
      </div>
      {data === undefined ? (
        <QueryPending error={error} />
      ) : (
        <OverviewBody
          overview={data}
          sort={sort}
          sorting={isPlaceholderData}
          onSortChange={setSort}
          view={view}
          onViewChange={setView}
        />
      )}
    </div>
  );
}

function OverviewBody({
  overview,
  sort,
  sorting,
  onSortChange,
  view,
  onViewChange,
}: {
  overview: Overview;
  sort: OverviewSort;
  /** True while the list shows the old order and the new order loads. */
  sorting: boolean;
  onSortChange: (sort: OverviewSort) => void;
  view: HistoryView;
  onViewChange: (view: HistoryView) => void;
}) {
  return (
    <>
      <ActiveAlertsBanner alerts={overview.active_alerts} />
      <div className="flex flex-wrap gap-3">
        <CountLink label={overview.counts.apps_label} />
        <CountLink label={overview.counts.containers_label} />
      </div>
      <Section title="Docker VM">
        {overview.vm ? (
          <VmTiles vm={overview.vm} />
        ) : (
          <p className="text-sm text-muted-foreground">No VM values yet. WT gets them at the next poll.</p>
        )}
        <ResourceBreakdown breakdown={overview.breakdown} />
        <HistoryCharts
          ranges={overview.ranges}
          query={(range) => vmHistoryQuery(range, view)}
          view={view}
          onViewChange={onViewChange}
        />
      </Section>
      {overview.traffic && <TrafficSection traffic={overview.traffic} />}
      <AppList overview={overview} sort={sort} sorting={sorting} onSortChange={onSortChange} />
    </>
  );
}

function CountLink({ label }: { label: string }) {
  return (
    <Link to="/apps" className="rounded-xl border bg-card px-4 py-3 text-lg font-semibold shadow-xs hover:bg-muted">
      {label}
    </Link>
  );
}

function VmTiles({ vm }: { vm: VmOut }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <Tile title="CPU" value={vm.cpu_label} percent={vm.cpu_percent} />
      <Tile title="Memory" value={vm.mem_label} percent={vm.mem_percent} detail={`Containers: ${vm.containers_mem_label}`} />
      <Tile title="Swap" value={vm.swap_label} percent={vm.swap_percent} />
      <Tile title="Disk" value={vm.disk_label} percent={vm.disk_percent} />
      <Tile title="Disk I/O" value={vm.disk_io_label} />
      <Tile title="Network" value={vm.network_label} />
      <Tile title="Load (1, 5, 15 min)" value={vm.load_label} />
      <Tile title="Uptime" value={vm.uptime_label} />
    </div>
  );
}

/** The Traffic (24 h) tiles. Each tile links to its worst app. */
function TrafficSection({ traffic }: { traffic: TrafficOverview }) {
  return (
    <Section title={traffic.title}>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {traffic.tiles.map((tile) => (
          <div key={tile.key} role="group" aria-label={tile.label} className="space-y-1 rounded-xl border bg-card p-3 shadow-xs">
            <p className="text-xs text-muted-foreground">{tile.label}</p>
            <p className="text-sm font-medium">{tile.value_label}</p>
            {tile.app_label && tile.path && (
              <Link to={tile.path} className="block truncate text-xs underline underline-offset-4">
                {tile.app_label}
              </Link>
            )}
          </div>
        ))}
      </div>
      {traffic.least_used_label && <p className="text-xs text-muted-foreground">{traffic.least_used_label}</p>}
    </Section>
  );
}

/** A current value, with a bar when the API gives a percent. */
function Tile({ title, value, percent, detail }: { title: string; value: string; percent?: number | null; detail?: string }) {
  return (
    <div className="space-y-1 rounded-xl border bg-card p-3 shadow-xs">
      <p className="text-xs text-muted-foreground">{title}</p>
      <p className="text-sm font-medium">{value}</p>
      {percent !== undefined && percent !== null && (
        <div
          role="meter"
          aria-label={title}
          aria-valuenow={Math.round(percent)}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div className="h-full rounded-full bg-series-1" style={{ width: `${String(Math.min(percent, 100))}%` }} />
        </div>
      )}
      {detail && <p className="text-xs text-muted-foreground">{detail}</p>}
    </div>
  );
}

function AppList({
  overview,
  sort,
  sorting,
  onSortChange,
}: {
  overview: Overview;
  sort: OverviewSort;
  sorting: boolean;
  onSortChange: (sort: OverviewSort) => void;
}) {
  const groups = useCollapsed("wt.overviewCollapsedGroups");
  const { data: sparklines } = useQuery(sparklinesQuery);
  return (
    <Section
      title="Apps"
      actions={
        overview.groups.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              Sort by
              <select
                aria-label="Sort apps by"
                value={sort}
                onChange={(event) => {
                  onSortChange(event.target.value as OverviewSort);
                }}
                className="rounded-md border bg-background px-1.5 py-0.5 text-xs text-foreground pointer-coarse:h-10 pointer-coarse:px-2 pointer-coarse:text-sm"
              >
                <option value="name">Name</option>
                <option value="cpu">CPU</option>
                <option value="memory">Memory</option>
              </select>
            </label>
            <ExpandCollapseAll
              onExpand={groups.expandAll}
              onCollapse={() => {
                groups.collapseAll(overview.groups.map((group) => group.label));
              }}
            />
          </div>
        )
      }
    >
      {overview.groups.length === 0 ? (
        <NoContainers className="text-sm" />
      ) : (
        <div aria-busy={sorting} className={cn("space-y-3", busyFade(sorting))}>
          {overview.groups.map((group) => (
            <GroupCard
              key={group.label}
              group={group}
              lines={sparklines?.containers}
              open={groups.isOpen(group.label)}
              onToggle={() => {
                groups.toggle(group.label);
              }}
            />
          ))}
        </div>
      )}
    </Section>
  );
}

/** An app group: the shared card with the sums, a link to the group on Apps and one row per container. */
function GroupCard({
  group,
  lines,
  open,
  onToggle,
}: {
  group: GroupUsage;
  lines: Record<string, SparklineData> | undefined;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <AppGroup
      label={group.label}
      count={group.containers.length}
      open={open}
      onToggle={onToggle}
      sums={group}
      headingLevel={3}
      actions={
        <Link
          to={`/apps?group=${encodeURIComponent(group.label)}`}
          aria-label={`Open ${group.label} on the Apps page`}
          title="Apps page"
          className={buttonClass({ variant: "ghost", size: "icon-xs" })}
        >
          <ArrowUpRight aria-hidden />
        </Link>
      }
    >
      {/* Fixed column widths: the columns of all group cards line up. The minimum width keeps
          the columns apart on a phone (the table scrolls to the side). */}
      <Table className="min-w-2xl table-fixed">
        <TableHeader>
          <TableRow>
            <TableHead className="w-[40%]">Name</TableHead>
            <TableHead className="w-[14%]">State</TableHead>
            <TableHead className="w-[23%]">CPU</TableHead>
            <TableHead className="w-[23%]">Memory</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {group.containers.map((item) => (
            <TableRow key={item.name}>
              <TableCell className="break-all whitespace-normal">
                <Link className="underline underline-offset-4" to={containerPath(item.name)}>
                  {item.name}
                </Link>
              </TableCell>
              <TableCell>
                <StateLabel state={item.state} />
              </TableCell>
              <TableCell>
                <UsageCell label={item.cpu_label} values={lines?.[item.name]?.cpu} title={`CPU of ${item.name}, last hour`} />
              </TableCell>
              <TableCell>
                <UsageCell label={item.mem_label} values={lines?.[item.name]?.mem} title={`Memory of ${item.name}, last hour`} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </AppGroup>
  );
}
