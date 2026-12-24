// One container: state, health, resources, traffic, errors, health checks, alerts, release source, update,
// events of the last 30 days (with the result of each update), link to the logs.
import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { containerHistoryQuery, containerQuery, overviewQuery } from "@/api/queries";
import type { ContainerDetail } from "@/api/types";
import { Breadcrumb } from "@/components/ui/Breadcrumb";
import { DetailList } from "@/components/ui/DetailList";
import { HealthBadge, StateLabel } from "@/components/containers/badges";
import { AlertSettings } from "@/components/containers/AlertSettings";
import { HealthChecks } from "@/components/containers/HealthChecks";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { HistoryCharts } from "@/components/metrics/MetricChart";
import { QueryPending } from "@/components/ui/QueryPending";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { ReleaseSource } from "@/components/containers/ReleaseSource";
import { Section } from "@/components/ui/Section";
import { UpdateBlock } from "@/components/containers/UpdateBlock";
import { buttonClass } from "@/components/ui/button";
import { ErrorsSection, TrafficSection } from "@/components/containers/TrafficSections";
import { usePageTitle } from "@/lib/pageTitle";
import { cn } from "@/lib/utils";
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
      {data === undefined ? <QueryPending error={error} /> : <Details container={data} />}
    </div>
  );
}

function Details({ container }: { container: ContainerDetail }) {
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
      {/* The key gives each container new charts: the charts never keep the history of an other container. */}
      <Resources key={container.name} name={container.name} />
      <ContainerTraffic key={`traffic-${container.name}`} name={container.name} />
      <HealthChecks
        key={`health-${container.name}`}
        name={container.name}
        config={container.health_config}
        uptime={container.uptime}
      />
      <AlertSettings key={`alerts-${container.name}`} name={container.name} config={container.alert_config} />
      {/* The key closes an open form: the form never saves into an other container. */}
      <ReleaseSource
        key={`source-${container.name}`}
        name={container.name}
        source={container.release_source}
        confirmed={container.source_confirmed}
      />
      <UpdateBlock update={container.update} status={container.status} />
      <Section title="Events (last 30 days)">
        {container.events.length === 0 ? (
          <p className="text-sm text-muted-foreground">No events in the last 30 days.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {container.events.map((event) => (
              <li key={`${event.time}-${event.kind}`}>
                <RelativeTime iso={event.time} />: {event.label}
                {event.impact_label && (
                  <>
                    {" · "}
                    <span className={cn(event.impact_worse && "font-medium text-destructive")}>{event.impact_label}</span>
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

/** The Traffic and Errors sections, with the ranges of the overview. */
function ContainerTraffic({ name }: { name: string }) {
  const { data: overview } = useQuery(overviewQuery);
  const ranges = overview?.ranges ?? [];
  return (
    <>
      <TrafficSection name={name} ranges={ranges} />
      <ErrorsSection name={name} ranges={ranges} />
    </>
  );
}

/** The current values (from the overview) and the charts of the container, with the shared range. */
function Resources({ name }: { name: string }) {
  const { data: overview } = useQuery(overviewQuery);
  const current = overview?.groups.flatMap((group) => group.containers).find((item) => item.name === name);
  return (
    <Section title="Resources">
      <DetailList
        items={[
          { term: "CPU", value: current?.cpu_label ?? "-" },
          { term: "Memory", value: current?.mem_label ?? "-" },
          { term: "Network", value: current?.network_label ?? "-" },
          { term: "Disk I/O", value: current?.disk_io_label ?? "-" },
        ]}
      />
      <HistoryCharts ranges={overview?.ranges ?? []} query={(range) => containerHistoryQuery(name, range)} />
    </Section>
  );
}
