// One container: its state, update, events, resources, traffic and errors, then the forms: checks,
// alerts and release source. A notification opens this page, so the news comes first.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { containerHistoryQuery, containerQuery, overviewQuery } from "@/api/queries";
import type { ContainerDetail } from "@/api/types";
import { AlertSettings } from "@/components/containers/AlertSettings";
import { HealthBadge, StateLabel } from "@/components/containers/badges";
import { EventList } from "@/components/containers/EventList";
import { HealthChecks } from "@/components/containers/HealthChecks";
import { HealthHelp } from "@/components/containers/HealthHelp";
import { ReleaseSource } from "@/components/containers/ReleaseSource";
import { ErrorsSection, TrafficSection } from "@/components/containers/TrafficSections";
import { UpdateBlock } from "@/components/containers/UpdateBlock";
import { HistoryCharts } from "@/components/metrics/HistoryCharts";
import { Breadcrumb } from "@/components/ui/Breadcrumb";
import { buttonClass } from "@/components/ui/button";
import { DetailList } from "@/components/ui/DetailList";
import { LeaveGuard } from "@/components/ui/LeaveGuard";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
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
      {/* The key: another container gets new charts and closed forms. A form never saves into another container. */}
      {data === undefined ? <QueryPending error={error} /> : <Details key={data.name} container={data} />}
    </div>
  );
}

function Details({ container }: { container: ContainerDetail }) {
  const { name } = container;
  // The forms with unsaved changes. The page has one guard for all of them, because the router
  // supports only one blocker at a time.
  const [healthChanged, setHealthChanged] = useState(false);
  const [alertsChanged, setAlertsChanged] = useState(false);
  const [sourceChanged, setSourceChanged] = useState(false);
  return (
    <>
      <LeaveGuard when={healthChanged || alertsChanged || sourceChanged} />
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
      />
      <EventList events={container.events} />
      <Metrics name={name} />
      <HealthChecks name={name} config={container.health_config} uptime={container.uptime} onChangedChange={setHealthChanged} />
      <AlertSettings name={name} config={container.alert_config} onChangedChange={setAlertsChanged} />
      <ReleaseSource
        name={name}
        source={container.release_source}
        confirmed={container.source_confirmed}
        onChangedChange={setSourceChanged}
      />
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
