// The container list: the Compose groups in API order, with one row per container.
// The admin can collapse a group, and the browser keeps the collapsed groups.
// ?group=<label> (a link from the Overview) opens that group and scrolls to it.
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";

import { containersQuery } from "@/api/queries";
import { AppGroup } from "@/components/containers/AppGroup";
import { CheckNow } from "@/components/containers/CheckNow";
import { ContainerTable } from "@/components/containers/ContainerTable";
import { NoContainers } from "@/components/containers/NoContainers";
import { useUsage } from "@/components/metrics/Usage";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { QueryPending } from "@/components/ui/QueryPending";
import { useCollapsed } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";

export function AppsPage() {
  usePageTitle("Apps");
  const { data, error } = useQuery(containersQuery);
  const focus = useSearchParams()[0].get("group");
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
      {data === undefined && <QueryPending error={error} text="Loading containers…" />}
      {data?.length === 0 && <NoContainers />}
      {data?.map((group) => (
        <AppGroup
          key={group.label}
          label={group.label}
          count={group.containers.length}
          open={groups.isOpen(group.label)}
          onToggle={() => {
            groups.toggle(group.label);
          }}
          sums={usage.group(group.label)}
          update={group.update}
          updateLabel={group.update_label}
          unhealthy={group.unhealthy_label}
          exited={group.exited_label}
          focus={group.label === focus}
        >
          {/* In the body, so that the header stays one clear tap target. */}
          <div className="flex justify-end pt-2">
            <CheckNow group={group.label} />
          </div>
          <ContainerTable containers={group.containers} usage={usage} />
        </AppGroup>
      ))}
    </div>
  );
}
