// App details: the container list. Compose groups in API order, one row per container,
// with the CPU, memory and traffic of each container and a Logs link (an icon next to the name).
// The Check now button of a group is in the group body: the header stays one clear tap target.
// The admin can collapse a group, or expand or collapse all groups. The browser keeps the
// collapsed groups in localStorage.
// ?group=<label> (a link from the Overview) opens that group and scrolls to it.
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, ScrollText } from "lucide-react";
import { Link, useSearchParams } from "react-router";

import { containersQuery } from "@/api/queries";
import type { ContainerOut, Group } from "@/api/types";
import { AppGroup } from "@/components/containers/AppGroup";
import { HealthBadge, StateLabel, StatusBadge } from "@/components/containers/badges";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { CheckNow } from "@/components/containers/CheckNow";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { NoContainers } from "@/components/containers/NoContainers";
import { QueryPending } from "@/components/ui/QueryPending";
import { Sparkline } from "@/components/metrics/Sparkline";
import { buttonClass } from "@/components/ui/button";
import { type Usage, UsageCell, useUsage } from "@/components/metrics/Usage";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useCollapsed } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";
import { containerLogsPath, containerPath } from "@/lib/paths";
import { cn } from "@/lib/utils";

export function AppsPage() {
  usePageTitle("Apps");
  const { data, error } = useQuery(containersQuery);
  const focus = useSearchParams()[0].get("group");
  // The group of ?group= is open, also if it was collapsed.
  const groups = useCollapsed("wt.collapsedGroups", focus);
  const usage = useUsage();

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">Apps</h1>
        <div className="flex flex-wrap items-center gap-3">
          {data !== undefined && data.length > 0 && (
            <ExpandCollapseAll
              onExpand={groups.expandAll}
              onCollapse={() => {
                groups.collapseAll(data.map((group) => group.label));
              }}
            />
          )}
          <CheckNow />
        </div>
      </div>
      {data === undefined ? (
        <QueryPending error={error} text="Loading containers…" />
      ) : data.length === 0 ? (
        <NoContainers />
      ) : (
        data.map((group) => (
          <GroupTable
            key={group.label}
            group={group}
            usage={usage}
            open={groups.isOpen(group.label)}
            focus={group.label === focus}
            onToggle={() => {
              groups.toggle(group.label);
            }}
          />
        ))
      )}
    </div>
  );
}

// The name column stays at the left when the table scrolls to the side (on a phone).
// A sticky cell must have a solid color, else the other cells show through it. The cell
// puts the row tint (stripe, hover) as a gradient layer on the card color.
const STICKY_NAME = "sticky left-0 z-10 bg-card";
const STICKY_ROW_TINT =
  "bg-linear-to-r group-even:from-muted/30 group-even:to-muted/30 group-hover:from-muted/50 group-hover:to-muted/50";

function GroupTable({
  group,
  usage,
  open,
  focus,
  onToggle,
}: {
  group: Group;
  usage: Usage;
  open: boolean;
  focus: boolean;
  onToggle: () => void;
}) {
  return (
    <AppGroup
      label={group.label}
      count={group.containers.length}
      open={open}
      onToggle={onToggle}
      sums={usage.group(group.label)}
      update={group.update}
      focus={focus}
    >
      <div className="flex justify-end pt-2">
        <CheckNow group={group.label} />
      </div>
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
          {group.containers.map((item) => (
            <TableRow key={item.name} className="group even:bg-muted/30">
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
                <UsageCell
                  label={usage.container(item.name)?.cpu_label}
                  values={usage.containerLine(item.name)?.cpu}
                  title={`CPU of ${item.name}, last hour`}
                />
              </TableCell>
              <TableCell>
                <UsageCell
                  label={usage.container(item.name)?.mem_used_label}
                  values={usage.containerLine(item.name)?.mem}
                  title={`Memory of ${item.name}, last hour`}
                />
              </TableCell>
              <TableCell>
                <TrafficCell item={item} />
              </TableCell>
              <TableCell>
                <Version item={item} />
              </TableCell>
              <TableCell>
                <StatusBadge status={item.status} label={item.status_label} severity={item.severity} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </AppGroup>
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
    <a className="inline-flex items-center gap-1 underline underline-offset-4" href={item.latest_url} target="_blank" rel="noreferrer">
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
