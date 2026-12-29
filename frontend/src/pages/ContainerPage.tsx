// One container: its state, update, events, resources, traffic and errors, then the settings: checks,
// alerts and release source. A notification opens this page, so the news comes first.
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { containerHistoryQuery, containerQuery, overviewQuery } from "@/api/queries";
import type { ContainerDetail } from "@/api/types";
import { HealthBadge, StateLabel } from "@/components/containers/badges";
import { ContainerSettings } from "@/components/containers/ContainerSettings";
import { EventList } from "@/components/containers/EventList";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { RELEASE_SOURCE_ID } from "@/components/containers/releaseSourceId";
import { CONTAINER_OPEN_KEY } from "@/components/containers/sections";
import { ErrorsSection, TrafficSection } from "@/components/containers/TrafficSections";
import { UpdateBlock } from "@/components/containers/UpdateBlock";
import { HistoryCharts } from "@/components/metrics/HistoryCharts";
import { Breadcrumb } from "@/components/ui/Breadcrumb";
import { buttonClass } from "@/components/ui/button";
import { DetailList } from "@/components/ui/DetailList";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { useExpanded } from "@/lib/collapsed";
import { usePageTitle } from "@/lib/pageTitle";
import { containerLogsPath } from "@/lib/paths";

export function ContainerPage() {
  const { name = "" } = useParams();
  usePageTitle(name);
  const { data, error } = useQuery(containerQuery(name));

  return (
    <div className="space-y-6">
      <Breadcrumb crumbs={[{ label: "Apps", to: "/apps" }, { label: name }]} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold break-all">{name}</h1>
        <Link to={containerLogsPath(name)} className={buttonClass({ variant: "outline", size: "sm" })}>
          Logs
        </Link>
      </div>
      {/* The key: another container gets new charts and forms. A form never saves into another container. */}
      {data === undefined ? <QueryPending error={error} /> : <Details key={data.name} container={data} />}
    </div>
  );
}

function Details({ container }: { container: ContainerDetail }) {
  const { name } = container;
  const sections = useExpanded(CONTAINER_OPEN_KEY);
  return (
    <>
      <DetailList
        items={[
          { term: "State", value: <StateLabel state={container.state} /> },
          {
            term: "Health",
            value: (
              <span className="inline-flex items-center gap-1">
                <HealthBadge health={container.health} label={container.health_label} />
                <HealthHelp />
              </span>
            ),
          },
          { term: "Image", value: container.image ?? "-", className: "break-all" },
          { term: "Running", value: container.tag ?? "-" },
        ]}
      />
      <UpdateBlock
        update={container.update}
        latestUrl={container.latest_url}
        status={container.status}
        statusDetail={container.status_detail}
        onAddSource={() => {
          sections.open([RELEASE_SOURCE_ID]);
        }}
      />
      <EventList events={container.events} />
      <Metrics name={name} />
      <ContainerSettings container={container} sections={sections} />
    </>
  );
}

/** The resources, the traffic and the errors. The overview gives the current values and the chart ranges. */
function Metrics({ name }: { name: string }) {
  const { data: overview } = useQuery(overviewQuery);
  const ranges = overview?.ranges ?? [];
  const current = overview?.groups.flatMap((group) => group.containers).find((item) => item.name === name);
  return (
    <>
      <Section title="Resources">
        <DetailList
          items={[
            { term: "CPU", value: current?.cpu_label ?? "-" },
            { term: "Memory", value: current?.mem_label ?? "-" },
            { term: "Network", value: current?.network_label ?? "-" },
            { term: "Disk I/O", value: current?.disk_io_label ?? "-" },
          ]}
        />
        <HistoryCharts ranges={ranges} query={(range) => containerHistoryQuery(name, range)} />
      </Section>
      <TrafficSection name={name} ranges={ranges} />
      <ErrorsSection name={name} ranges={ranges} />
    </>
  );
}
