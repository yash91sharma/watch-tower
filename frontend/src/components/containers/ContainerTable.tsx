// The containers of a group on the Apps page: one row per container, with its CPU, memory and
// traffic, and a Logs link (an icon next to the name).
import { ExternalLink, ScrollText } from "lucide-react";
import { Link } from "react-router";

import type { ContainerOut } from "@/api/types";
import { HealthBadge, StateLabel, StatusBadge } from "@/components/containers/badges";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { Sparkline } from "@/components/metrics/Sparkline";
import { type Usage, UsageCell } from "@/components/metrics/Usage";
import { buttonClass } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { containerLogsPath, containerPath } from "@/lib/paths";
import { cn } from "@/lib/utils";

// The name column stays at the left when the table scrolls to the side (on a phone).
// A sticky cell must have a solid color, else the other cells show through it. The cell
// puts the row tint (stripe, hover) as a gradient layer on the card color.
const STICKY_NAME = "sticky left-0 z-10 bg-card";
const STICKY_ROW_TINT =
  "bg-linear-to-r group-even:from-muted/30 group-even:to-muted/30 group-hover:from-muted/50 group-hover:to-muted/50";

export function ContainerTable({ containers, usage }: { containers: ContainerOut[]; usage: Usage }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className={STICKY_NAME}>Name</TableHead>
          <TableHead>State</TableHead>
          <TableHead>
            <span className="inline-flex items-center gap-1">
              Health
              <HealthHelp />
            </span>
          </TableHead>
          <TableHead>CPU</TableHead>
          <TableHead>Memory</TableHead>
          <TableHead>Traffic</TableHead>
          <TableHead>Version</TableHead>
          <TableHead>Update</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {containers.map((item) => (
          <ContainerRow key={item.name} item={item} usage={usage} />
        ))}
      </TableBody>
    </Table>
  );
}

function ContainerRow({ item, usage }: { item: ContainerOut; usage: Usage }) {
  const current = usage.container(item.name);
  const lines = usage.containerLine(item.name);
  return (
    <TableRow className="group even:bg-muted/30">
      <TableCell className={cn(STICKY_NAME, STICKY_ROW_TINT, "max-sm:whitespace-normal")}>
        <div className="flex items-center gap-1 max-sm:w-36">
          <Link className="font-medium underline underline-offset-4 max-sm:break-all" to={containerPath(item.name)}>
            {item.name}
          </Link>
          <Link
            to={containerLogsPath(item.name)}
            aria-label={`Logs of ${item.name}`}
            title="Logs"
            className={buttonClass({ variant: "ghost", size: "icon-xs" })}
          >
            <ScrollText aria-hidden />
          </Link>
        </div>
      </TableCell>
      <TableCell>
        <StateLabel state={item.state} />
      </TableCell>
      <TableCell>
        <HealthBadge health={item.health} label={item.health_label} />
      </TableCell>
      <TableCell>
        <UsageCell label={current?.cpu_label} values={lines?.cpu} title={`CPU of ${item.name}, last hour`} />
      </TableCell>
      <TableCell>
        <UsageCell label={current?.mem_used_label} values={lines?.mem} title={`Memory of ${item.name}, last hour`} />
      </TableCell>
      <TableCell>
        <TrafficCell item={item} />
      </TableCell>
      <TableCell>
        <Version item={item} />
      </TableCell>
      <TableCell>
        <StatusBadge status={item.status} label={item.status_label} severity={item.severity} detail={item.status_detail} />
      </TableCell>
    </TableRow>
  );
}

/**
 * The requests per minute and the server error % of the last hour (only the requests on a
 * phone), with a sparkline of the requests. A red dot: an open traffic or log alert.
 */
function TrafficCell({ item }: { item: ContainerOut }) {
  const traffic = item.traffic;
  if (!traffic) return "-";
  return (
    <div className="flex flex-col items-start gap-1 whitespace-nowrap">
      <span className="inline-flex items-center gap-1.5">
        {traffic.alert && (
          <span className="size-2 shrink-0 rounded-full bg-destructive">
            <span className="sr-only">Open traffic or log alert</span>
          </span>
        )}
        <span className="max-sm:hidden">{traffic.label}</span>
        <span className="sm:hidden">{traffic.short_label}</span>
      </span>
      <Sparkline values={traffic.requests} label={`Requests of ${item.name}, last hour`} />
    </div>
  );
}

/**
 * The version: "running → latest" when the API status is "update", else the running version.
 * The latest version links to its GitHub release (with no update, it is the running version).
 */
function Version({ item }: { item: ContainerOut }) {
  if (!item.latest_url) return item.tag ?? "-";
  const latest = (
    <a
      className="inline-flex items-center gap-1 underline underline-offset-4"
      href={item.latest_url}
      target="_blank"
      rel="noreferrer"
    >
      {item.latest_version}
      <ExternalLink aria-hidden className="size-3.5 shrink-0" />
    </a>
  );
  if (item.status !== "update") return latest;
  return (
    <span className="inline-flex items-center gap-1">
      {item.tag ?? "-"} → {latest}
    </span>
  );
}
