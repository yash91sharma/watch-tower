// The app list of the Overview: a card per app group with the CPU and memory of its containers.
// The API sorts the list.
import { useQuery } from "@tanstack/react-query";
import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router";

import { sparklinesQuery } from "@/api/queries";
import type { GroupUsage, Overview, OverviewSort, SparklineData } from "@/api/types";
import { AppGroup } from "@/components/containers/AppGroup";
import { HealthBadge, StateLabel } from "@/components/containers/badges";
import { NoContainers } from "@/components/containers/NoContainers";
import { UsageCell } from "@/components/metrics/Usage";
import { buttonClass } from "@/components/ui/button";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { Section } from "@/components/ui/Section";
import { Select, type SelectOption } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useCollapsed } from "@/lib/collapsed";
import { containerPath } from "@/lib/paths";
import { busyFade, cn } from "@/lib/utils";

const SORTS: SelectOption<OverviewSort>[] = [
  { value: "name", label: "Name" },
  { value: "cpu", label: "CPU" },
  { value: "memory", label: "Memory" },
];

// On a phone, a row is a grid that fits the screen: the name with the state below it, the CPU and the
// memory. On a larger screen, it is a table row with fixed column widths.
const PHONE_ROW = "max-sm:grid max-sm:grid-cols-[minmax(0,1fr)_8rem_6.5rem] max-sm:items-center";
const PHONE_STATE = "max-sm:col-start-1 max-sm:row-start-2 max-sm:pt-0";
const PHONE_USAGE = "max-sm:row-span-2 max-sm:row-start-1";

export function AppList({
  overview,
  sort,
  sorting,
  onSortChange,
}: {
  overview: Overview;
  sort: OverviewSort;
  /** True while the list shows the old order and the new order loads. */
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
              <Select
                aria-label="Sort apps by"
                size="xs"
                className="px-1.5 text-foreground"
                value={sort}
                options={SORTS}
                onChange={onSortChange}
              />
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
      unhealthy={group.unhealthy_label}
      exited={group.exited_label}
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
      {/* Fixed column widths: the columns of all group cards line up. */}
      <Table className="table-fixed max-sm:block sm:min-w-2xl">
        <TableHeader className="max-sm:block">
          <TableRow className={cn(PHONE_ROW, "max-sm:*:w-auto max-sm:*:content-center")}>
            <TableHead className="w-[40%]">Name</TableHead>
            <TableHead className="w-[14%] max-sm:hidden">State</TableHead>
            <TableHead className="w-[23%]">CPU</TableHead>
            <TableHead className="w-[23%]">Memory</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className="max-sm:block">
          {group.containers.map((item) => (
            <TableRow key={item.name} className={PHONE_ROW}>
              <TableCell className="break-all whitespace-normal">
                <Link className="underline underline-offset-4" to={containerPath(item.name)}>
                  {item.name}
                </Link>
              </TableCell>
              <TableCell className={PHONE_STATE}>
                <div className="flex flex-col items-start gap-1">
                  <StateLabel state={item.state} />
                  {/* Only a problem shows here. The Apps page shows the health of each container. */}
                  {item.health === "unhealthy" && <HealthBadge health={item.health} label={item.health_label} />}
                </div>
              </TableCell>
              <TableCell className={cn(PHONE_USAGE, "max-sm:col-start-2")}>
                <UsageCell label={item.cpu_label} values={lines?.[item.name]?.cpu} title={`CPU of ${item.name}, last hour`} />
              </TableCell>
              <TableCell className={cn(PHONE_USAGE, "max-sm:col-start-3")}>
                <UsageCell
                  label={
                    <>
                      <span className="max-sm:hidden">{item.mem_label}</span>
                      <span className="sm:hidden">{item.mem_used_label}</span>
                    </>
                  }
                  values={lines?.[item.name]?.mem}
                  title={`Memory of ${item.name}, last hour`}
                />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </AppGroup>
  );
}
