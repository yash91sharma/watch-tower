// The health checks of a container: the uptime check (URL, interval, failures, last result, Check now)
// and the crash alert (on or off, wait). An empty input uses the Settings default. The API gives
// the options and the default labels, and converts the text of each input.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type SubmitEvent, useEffect } from "react";

import { api, unwrap } from "@/api/client";
import { containersQuery, showSavedContainer } from "@/api/queries";
import type { HealthConfig, HealthConfigIn, Uptime } from "@/api/types";
import { HEALTH_HELP } from "@/components/containers/settingsHelp";
import { Button } from "@/components/ui/button";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { SaveActions } from "@/components/ui/SaveActions";
import { Section } from "@/components/ui/Section";
import { keysOf, toBody, toFormValues, useDraftForm } from "@/lib/draftForm";

type Key = keyof HealthConfigIn;

// The label of each input, also for the field errors of the API. The same labels as on the Settings page.
const LABELS: Record<Key, string> = {
  uptime_url: "Uptime check: URL",
  uptime_interval_minutes: "Uptime check: interval",
  uptime_failures: "Uptime check: failures before alert",
  crash_alert: "Crash alert",
  crash_wait_minutes: "Crash alert: wait (minutes)",
};

interface HealthChecksProps {
  name: string;
  config: HealthConfig;
  uptime: Uptime | null;
  /** Tells the page if the form has unsaved changes. */
  onChangedChange: (changed: boolean) => void;
}

export function HealthChecks({ name, config, uptime, onChangedChange }: HealthChecksProps) {
  const queryClient = useQueryClient();
  const form = useDraftForm(toFormValues(keysOf(LABELS), config));
  useEffect(() => {
    onChangedChange(form.changed);
  }, [form.changed, onChangedChange]);

  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/api/containers/{name}/health-config", {
          params: { path: { name } },
          body: toBody<HealthConfigIn>(form.values),
        }),
      ),
    onSuccess: (saved) => {
      showSavedContainer(queryClient, name, { health_config: saved });
      form.discard();
    },
  });
  const check = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/containers/{name}/uptime-check", { params: { path: { name } } })),
    // The container, its badge and the list change too.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: containersQuery.queryKey }),
  });

  function update(key: Key, value: string) {
    form.update(key, value);
    save.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  const urlChanged = form.isChanged("uptime_url");
  const intervals = config.interval_options.map((item) => ({
    value: item.minutes === null ? "" : String(item.minutes),
    label: item.label,
  }));
  const crashOptions = config.crash_alert_options.map((item) => ({
    value: item.value === null ? "" : String(item.value),
    label: item.label,
  }));

  // The default of each input. A saved value hides the placeholder, so the (i) popup shows it too.
  const defaults: Partial<Record<Key, string>> = {
    uptime_interval_minutes: config.interval_options.find((item) => item.minutes === null)?.label,
    uptime_failures: config.failures_default_label,
    crash_alert: config.crash_alert_options.find((item) => item.value === null)?.label,
    crash_wait_minutes: config.crash_wait_default_label,
  };

  function help(key: Key) {
    return <HelpButton title={LABELS[key]} help={HEALTH_HELP[key]} defaultText={defaults[key]} />;
  }

  return (
    <Section title="Health checks">
      <form className="space-y-4" onSubmit={onSubmit}>
        <div className="space-y-3">
          <Field
            label={LABELS.uptime_url}
            help={help("uptime_url")}
            inputMode="url"
            placeholder="http://app:8080/health"
            value={form.values.uptime_url}
            onChange={(value) => {
              update("uptime_url", value);
            }}
          />
          <SelectField
            label={LABELS.uptime_interval_minutes}
            help={help("uptime_interval_minutes")}
            value={form.values.uptime_interval_minutes}
            options={intervals}
            onChange={(value) => {
              update("uptime_interval_minutes", value);
            }}
          />
          <Field
            label={LABELS.uptime_failures}
            help={help("uptime_failures")}
            inputMode="numeric"
            placeholder={config.failures_default_label}
            value={form.values.uptime_failures}
            onChange={(value) => {
              update("uptime_failures", value);
            }}
          />
          {config.uptime_url === null ? (
            <MutedText>No uptime check. Enter a URL to check the app.</MutedText>
          ) : (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              {/* The check and its result are for the saved URL. */}
              {urlChanged ? <MutedText>Save the URL to check it.</MutedText> : <UptimeResult uptime={uptime} />}
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={check.isPending || urlChanged}
                onClick={() => {
                  check.mutate();
                }}
              >
                Check now
              </Button>
            </div>
          )}
          <FormError error={check.error} />
        </div>
        <div className="space-y-3">
          <SelectField
            label={LABELS.crash_alert}
            help={help("crash_alert")}
            value={form.values.crash_alert}
            options={crashOptions}
            onChange={(value) => {
              update("crash_alert", value);
            }}
          />
          <Field
            label={LABELS.crash_wait_minutes}
            help={help("crash_wait_minutes")}
            inputMode="numeric"
            placeholder={config.crash_wait_default_label}
            value={form.values.crash_wait_minutes}
            onChange={(value) => {
              update("crash_wait_minutes", value);
            }}
          />
        </div>
        <FormError error={save.error} labels={LABELS} />
        <SaveActions
          size="sm"
          changed={form.changed}
          saving={save.isPending}
          saved={save.isSuccess}
          onDiscard={() => {
            form.discard();
            save.reset();
          }}
        />
      </form>
    </Section>
  );
}

/** The state and the last result, for example "Down · HTTP 502 · 5 minutes ago". */
function UptimeResult({ uptime }: { uptime: Uptime | null }) {
  if (uptime === null) {
    return <span className="text-muted-foreground">WT checks the URL in about 2 minutes.</span>;
  }
  return (
    <span>
      {uptime.label}
      {uptime.detail !== null && ` · ${uptime.detail}`}
      {uptime.last_checked !== null && (
        <>
          {" · "}
          <RelativeTime iso={uptime.last_checked} />
        </>
      )}
    </span>
  );
}
