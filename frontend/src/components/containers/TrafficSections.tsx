// The Traffic and Errors sections of the container page, with the shared range.
// Traffic: the charts of the API. The section does not show when the app had no requests.
// Errors: the chart of the error and warning lines, and the top error types of the range.
import { keepPreviousData, queryOptions, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { containerErrorsQuery, containerTrafficQuery } from "@/api/queries";
import type { ErrorsOut, ErrorTypeOut, Range } from "@/api/types";
import { HistoryCharts } from "@/components/metrics/HistoryCharts";
import { Badge } from "@/components/ui/badge";
import { MutedText } from "@/components/ui/MutedText";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { Section } from "@/components/ui/Section";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useMetricsRange } from "@/lib/metricsRange";

export function TrafficSection({ name, ranges }: { name: string; ranges: Range[] }) {
  const [range] = useMetricsRange(ranges);
  const { data } = useQuery({ ...containerTrafficQuery(name, range), placeholderData: keepPreviousData });
  if (data === undefined || data.charts.length === 0) return null;
  return (
    <Section title="Traffic">
      <HistoryCharts ranges={ranges} query={(key) => containerTrafficQuery(name, key)} />
    </Section>
  );
}

export function ErrorsSection({ name, ranges }: { name: string; ranges: Range[] }) {
  const [range] = useMetricsRange(ranges);
  const { data } = useQuery({ ...containerErrorsQuery(name, range), placeholderData: keepPreviousData });
  return (
    <Section title="Errors">
      <HistoryCharts
        ranges={ranges}
        query={(key) => queryOptions({ ...containerErrorsQuery(name, key), select: (errors: ErrorsOut) => errors.history })}
      />
      {data !== undefined && <TopErrors items={data.top} />}
    </Section>
  );
}

/** The top error types: text, count, first and last seen, a "new" label and the link to the lines. */
function TopErrors({ items }: { items: ErrorTypeOut[] }) {
  if (items.length === 0) return <MutedText>No errors in this range.</MutedText>;
  return (
    <Table aria-label="Top errors">
      <TableHeader>
        <TableRow>
          <TableHead>Error</TableHead>
          <TableHead>Count</TableHead>
          <TableHead>First seen</TableHead>
          <TableHead>Last seen</TableHead>
          <TableHead>
            <span className="sr-only">Lines</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={`${item.source}-${item.text}`} className="even:bg-muted/30">
            <TableCell className="max-w-md whitespace-normal">
              <span className="font-mono text-xs break-all">{item.text}</span>{" "}
              {item.new && <Badge variant="warning">new</Badge>}
              {item.source === "request" && <span className="block text-xs text-muted-foreground">Failed request</span>}
            </TableCell>
            <TableCell>{item.count.toLocaleString("en-US")}</TableCell>
            <TableCell>
              <RelativeTime iso={item.first_seen} />
            </TableCell>
            <TableCell>
              <RelativeTime iso={item.last_seen} />
            </TableCell>
            <TableCell>
              <Link to={item.logs_path} className="underline underline-offset-4">
                Show lines
              </Link>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
