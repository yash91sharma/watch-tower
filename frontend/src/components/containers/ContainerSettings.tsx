// The settings of a container in expandable sections. All start closed. One Save bar saves the health checks and
// the alerts. It shows only when there is something to save, because most of the page is charts. The release
// source has its own buttons. A closed section with changes says "Unsaved", and a save error opens the sections
// of the wrong fields.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, type SubmitEvent, useState } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { showSavedContainer } from "@/api/queries";
import type { AlertConfigIn, ContainerDetail, HealthConfigIn } from "@/api/types";
import { AlertFields } from "@/components/containers/AlertFields";
import { HealthFields } from "@/components/containers/HealthFields";
import { ReleaseSource } from "@/components/containers/ReleaseSource";
import { RELEASE_SOURCE_ID } from "@/components/containers/releaseSourceId";
import { CONTAINER_SECTIONS, type ContainerSectionId } from "@/components/containers/sections";
import {
  ALERT_KEYS,
  ALERTS,
  alertValues,
  type ContainerSettingKey,
  HEALTH_KEYS,
  LABELS,
  SECTION_KEYS,
  sectionsOf,
} from "@/components/containers/settingFields";
import { CollapsibleSection } from "@/components/ui/CollapsibleSection";
import { ExpandCollapseAll } from "@/components/ui/ExpandCollapseAll";
import { LeaveGuard } from "@/components/ui/LeaveGuard";
import { SaveBar } from "@/components/ui/SaveBar";
import type { useExpanded } from "@/lib/collapsed";
import { toBody, toFormValues, useDraftForm } from "@/lib/draftForm";

const FORM_ID = "container-settings-form";

interface ContainerSettingsProps {
  container: ContainerDetail;
  sections: ReturnType<typeof useExpanded>;
}

export function ContainerSettings({ container, sections }: ContainerSettingsProps) {
  const { name, health_config: health, alert_config: alerts } = container;
  const queryClient = useQueryClient();
  const form = useDraftForm<ContainerSettingKey>({ ...toFormValues(HEALTH_KEYS, health), ...alertValues(alerts) });
  const [sourceChanged, setSourceChanged] = useState(false);

  const save = useMutation({
    // Only the part with changes. If the second part has an error, the first one stays saved.
    mutationFn: async () => {
      const params = { path: { name } };
      if (HEALTH_KEYS.some(form.isChanged)) {
        const body = toBody<HealthConfigIn>(toFormValues(HEALTH_KEYS, form.values));
        const saved = unwrap(await api.PUT("/api/containers/{name}/health-config", { params, body }));
        showSavedContainer(queryClient, name, { health_config: saved });
      }
      if (ALERT_KEYS.some(form.isChanged)) {
        const body = toBody<AlertConfigIn>(toFormValues(ALERT_KEYS, form.values));
        const saved = unwrap(await api.PUT("/api/containers/{name}/alert-config", { params, body }));
        showSavedContainer(queryClient, name, { alert_config: saved });
      }
    },
    onSuccess: () => {
      form.discard();
    },
    onError: (error) => {
      sections.open(sectionsOf(error instanceof ApiError ? error.fields.map((item) => item.field) : []));
    },
  });

  function update(key: ContainerSettingKey, value: string) {
    form.update(key, value);
    save.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  const alertProps = { config: alerts, values: form.values, onChange: update };
  const parts: Record<ContainerSectionId, { summary: string; unsaved: boolean; content: ReactNode }> = {
    health: {
      summary: health.summary,
      unsaved: SECTION_KEYS.health.some(form.isChanged),
      content: <HealthFields name={name} config={health} uptime={container.uptime} form={form} onChange={update} />,
    },
    traffic: {
      summary: alerts.traffic_summary,
      unsaved: SECTION_KEYS.traffic.some(form.isChanged),
      content: <AlertFields alerts={ALERTS.traffic} {...alertProps} />,
    },
    logs: {
      summary: alerts.log_summary,
      unsaved: SECTION_KEYS.logs.some(form.isChanged),
      content: <AlertFields alerts={ALERTS.logs} {...alertProps} />,
    },
    [RELEASE_SOURCE_ID]: {
      summary: container.source_summary,
      unsaved: sourceChanged,
      content: (
        <ReleaseSource
          name={name}
          source={container.release_source}
          confirmed={container.source_confirmed}
          onChangedChange={setSourceChanged}
        />
      ),
    },
  };

  function renderSection({ id, title }: (typeof CONTAINER_SECTIONS)[number]) {
    const { summary, unsaved, content } = parts[id];
    return (
      <CollapsibleSection
        key={id}
        id={id}
        title={title}
        level={3}
        summary={summary}
        unsaved={unsaved}
        open={sections.isOpen(id)}
        onToggle={() => {
          sections.toggle(id);
        }}
      >
        {content}
      </CollapsibleSection>
    );
  }

  return (
    <>
      <LeaveGuard when={form.changed || sourceChanged} />
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Container settings</h2>
          <ExpandCollapseAll
            onExpand={() => {
              sections.expandAll(CONTAINER_SECTIONS.map((item) => item.id));
            }}
            onCollapse={sections.collapseAll}
          />
        </div>
        <form id={FORM_ID} className="space-y-4" onSubmit={onSubmit}>
          {CONTAINER_SECTIONS.filter(({ id }) => id !== RELEASE_SOURCE_ID).map(renderSection)}
        </form>
        {CONTAINER_SECTIONS.filter(({ id }) => id === RELEASE_SOURCE_ID).map(renderSection)}
      </div>
      {/* A direct child of the page, so that it stays in view on all of the page. */}
      {(form.changed || save.isSuccess) && (
        <SaveBar
          form={FORM_ID}
          error={save.error}
          labels={LABELS}
          changed={form.changed}
          saving={save.isPending}
          saved={save.isSuccess}
          onDiscard={() => {
            form.discard();
            save.reset();
          }}
        />
      )}
    </>
  );
}
