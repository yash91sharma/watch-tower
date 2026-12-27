// Overview (the home page): active alerts, the Docker VM, the traffic and the app list.
// The backend gives all values, labels, rankings and sorting.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { sortedOverviewQuery, vmHistoryQuery } from "@/api/queries";
import type { HistoryView, OverviewSort } from "@/api/types";
import { AppList } from "@/components/containers/AppList";
import { ActiveAlertsBanner } from "@/components/metrics/ActiveAlertsBanner";
import { HistoryCharts } from "@/components/metrics/HistoryCharts";
import { MetricsHelp } from "@/components/metrics/MetricsHelp";
import { ResourceBreakdown } from "@/components/metrics/ResourceBreakdown";
import { TrafficTiles } from "@/components/metrics/TrafficTiles";
import { VmTiles } from "@/components/metrics/VmTiles";
import { MutedText } from "@/components/ui/MutedText";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { usePageTitle } from "@/lib/pageTitle";
import { useStoredState } from "@/lib/storage";

const parseSort = (raw: string | null): OverviewSort => (raw === "cpu" || raw === "memory" ? raw : "name");
const parseView = (raw: string | null): HistoryView => (raw === "by_app" ? "by_app" : "total");

export function OverviewPage() {
  usePageTitle("Overview");
  const [sort, setSort] = useStoredState("wt.overviewSort", parseSort);
  const [view, setView] = useStoredState("wt.vmChartView", parseView);
  // A sort change keeps the old data on the screen until the new order comes. The page
  // does not get shorter, so the scroll position stays.
  const { data, error, isPlaceholderData } = useQuery({
    ...sortedOverviewQuery(sort),
    placeholderData: keepPreviousData,
  });

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-1">
        <h1 className="text-xl font-semibold">Overview</h1>
        <MetricsHelp />
      </div>
      {data === undefined ? (
        <QueryPending error={error} />
      ) : (
        <>
          <ActiveAlertsBanner alerts={data.active_alerts} />
          <div className="flex flex-wrap gap-3">
            <CountLink label={data.counts.apps_label} />
            <CountLink label={data.counts.containers_label} />
          </div>
          <Section title="Docker VM">
            {data.vm ? <VmTiles vm={data.vm} /> : <MutedText>No VM values yet. WT gets them at the next poll.</MutedText>}
            <ResourceBreakdown breakdown={data.breakdown} />
            <HistoryCharts
              ranges={data.ranges}
              query={(range) => vmHistoryQuery(range, view)}
              view={view}
              onViewChange={setView}
            />
          </Section>
          {data.traffic && <TrafficTiles traffic={data.traffic} />}
          <AppList overview={data} sort={sort} sorting={isPlaceholderData} onSortChange={setSort} />
        </>
      )}
    </div>
  );
}

function CountLink({ label }: { label: string }) {
  return (
    <Link to="/apps" className="rounded-xl border bg-card px-4 py-3 text-lg font-semibold shadow-xs hover:bg-muted">
      {label}
    </Link>
  );
}
