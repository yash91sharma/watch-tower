// The containers of a group on the Apps page: one row per container, with its CPU, memory and
// traffic, and a Logs link (an icon next to the name).
import { ScrollText } from "lucide-react";
import { Link } from "react-router";

import type { ContainerOut } from "@/api/types";
import { HealthBadge, StateLabel, StatusBadge } from "@/components/containers/badges";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { ReleaseLink } from "@/components/containers/ReleaseLink";
import { Sparkline } from "@/components/metrics/Sparkline";
import { type Usage, UsageCell } from "@/components/metrics/Usage";
import { buttonClass } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { containerLogsPath, containerPath } from "@/lib/paths";
import { cn } from "@/lib/utils";

// The name column stays at the left when the table scrolls to the side (on a tablet).
// A sticky cell must have a solid color, else the other cells show through it. The cell
// puts the row tint (stripe, hover) as a gradient layer on the card color.
const STICKY_NAME = "sm:sticky sm:left-0 sm:z-10 sm:bg-card";
const STICKY_ROW_TINT =
  "sm:bg-linear-to-r sm:group-even:from-muted/30 sm:group-even:to-muted/30 sm:group-hover:from-muted/50 sm:group-hover:to-muted/50";

// On a phone, a row is a grid of 3 lines that fits the screen: the name and the update status, then the
// state, the health and the version, then the CPU, the memory and the traffic.
const PHONE_ROW = "max-sm:grid max-sm:grid-cols-12 max-sm:items-center max-sm:py-1";
const PHONE = {
  name: "max-sm:col-span-7 max-sm:row-start-1 max-sm:py-1 max-sm:whitespace-normal",
  update: "max-sm:col-span-5 max-sm:col-start-8 max-sm:row-start-1 max-sm:justify-self-end max-sm:py-1",
  state: "max-sm:col-span-4 max-sm:row-start-2 max-sm:py-1",
  health: "max-sm:col-span-3 max-sm:row-start-2 max-sm:px-0 max-sm:py-1",
  version: "max-sm:col-span-5 max-sm:row-start-2 max-sm:py-1 max-sm:text-right max-sm:wrap-anywhere max-sm:whitespace-normal",
  cpu: "max-sm:col-span-5 max-sm:row-start-3 max-sm:py-1",
  memory: "max-sm:col-span-4 max-sm:row-start-3 max-sm:py-1",
  // The sparkline gets smaller on a very narrow phone.
  traffic: "max-sm:col-span-3 max-sm:row-start-3 max-sm:px-0 max-sm:py-1 max-sm:[&_svg]:w-full max-sm:[&_svg]:max-w-20",
};

export function ContainerTable({ containers, usage }: { containers: ContainerOut[]; usage: Usage }) {
  return (
    <Table className="max-sm:block">
      <TableHeader className="max-sm:sr-only">
        <TableRow>
          <TableHead className={STICKY_NAME}>Name</TableHead>
          <TableHead>State</TableHead>
          <TableHead>
            <span className="inline-flex items-center gap-1">
              Health
              {/* On a phone, the header is only for screen readers. The container page has this button too. */}
              <span className="max-sm:hidden">
                <HealthHelp />
              </span>
            </span>
          </TableHead>
          <TableHead>CPU</TableHead>
          <TableHead>Memory</TableHead>
          <TableHead>Traffic</TableHead>
          <TableHead>Version</TableHead>
          <TableHead>Update</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody className="max-sm:block">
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
    <TableRow className={cn("group even:bg-muted/30", PHONE_ROW)}>
      <TableCell className={cn(STICKY_NAME, STICKY_ROW_TINT, PHONE.name)}>
        <div className="flex items-center gap-1">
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
      <TableCell className={PHONE.state}>
        <StateLabel state={item.state} />
      </TableCell>
      <TableCell className={PHONE.health}>
        <HealthBadge health={item.health} label={item.health_label} />
      </TableCell>
      <TableCell className={PHONE.cpu}>
        <UsageCell label={current?.cpu_label} values={lines?.cpu} title={`CPU of ${item.name}, last hour`} />
      </TableCell>
      <TableCell className={PHONE.memory}>
        <UsageCell label={current?.mem_used_label} values={lines?.mem} title={`Memory of ${item.name}, last hour`} />
      </TableCell>
      <TableCell className={PHONE.traffic}>
        <TrafficCell item={item} />
      </TableCell>
      <TableCell className={PHONE.version}>
        <Version item={item} />
      </TableCell>
      <TableCell className={PHONE.update}>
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
  const latest = <ReleaseLink version={item.latest_version} url={item.latest_url} />;
  if (item.status !== "update") return latest;
  return (
    <span className="inline-flex items-center gap-1 max-sm:flex-wrap max-sm:justify-end">
      {/* One part: when a long version wraps, the arrow stays with the old version. */}
      <span>{item.tag ?? "-"} →</span> {latest}
    </span>
  );
}
