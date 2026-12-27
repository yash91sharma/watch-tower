// The charts of a history response, for the shared range.
import { keepPreviousData, type QueryKey, useQuery, type UseQueryOptions } from "@tanstack/react-query";

import type { History, HistoryView, Range, RangeKey } from "@/api/types";
import { MetricChart } from "@/components/metrics/MetricChart";
import { QueryPending } from "@/components/ui/QueryPending";
import { useMetricsRange } from "@/lib/metricsRange";
import { busyFade, cn } from "@/lib/utils";

const VIEWS: { key: HistoryView; label: string }[] = [
  { key: "total", label: "Total" },
  { key: "by_app", label: "By app" },
];

/**
 * The charts of the history of the shared range, two per row on a large screen.
 * Optional `view` and `onViewChange` show a "Total" / "By app" toggle above the charts.
 * A range or view change keeps the old charts (faded) until the new history comes, so the
 * page does not get shorter and the scroll position stays.
 */
export function HistoryCharts<Data, Key extends QueryKey>({
  ranges,
  query,
  view,
  onViewChange,
}: {
  ranges: Range[];
  /** The query of the history. A `select` can take the history from a larger answer. */
  query: (range: RangeKey) => UseQueryOptions<Data, Error, History, Key>;
  view?: HistoryView;
  onViewChange?: (view: HistoryView) => void;
}) {
  const [range] = useMetricsRange(ranges);
  const { data, error, isPlaceholderData } = useQuery({ ...query(range), placeholderData: keepPreviousData });
  if (data === undefined) return <QueryPending error={error} text="Loading charts…" />;
  return (
    <div className="space-y-3">
      {view !== undefined && onViewChange !== undefined && (
        <div className="flex items-center justify-end gap-1" role="group" aria-label="Chart view">
          {VIEWS.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={view === item.key}
              onClick={() => {
                onViewChange(item.key);
              }}
              className="rounded-md border px-2.5 py-1 text-xs font-medium aria-pressed:border-primary aria-pressed:bg-accent aria-pressed:text-foreground"
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
      <div aria-busy={isPlaceholderData} className={cn("grid gap-3 lg:grid-cols-2", busyFade(isPlaceholderData))}>
        {data.charts.map((chart) => (
          <MetricChart
            key={`${chart.key}-${view ?? "total"}`}
            chart={chart}
            times={data.times}
            ranges={ranges}
            emptyLabel={data.empty_label}
            markers={data.markers}
          />
        ))}
      </div>
    </div>
  );
}
