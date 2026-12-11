// The health checks of a container: the uptime check (URL, interval, failures, last result, Check now)
// and the crash alert (on or off, wait). An empty input uses the Settings default. The API gives
// the options and the default labels, and converts the text of each input.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "@/api/client";
import { containersQuery } from "@/api/queries";
import type { HealthConfig, HealthConfigIn, Uptime } from "@/api/types";
import { Field, SelectField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { Section } from "@/components/ui/Section";
import { Button } from "@/components/ui/button";

type Key = keyof HealthConfigIn;

// The label of each input, also for the field errors of the API. The same labels as on the Settings page.
const LABELS: Record<Key, string> = {
  uptime_url: "Uptime check: URL",
  uptime_interval_minutes: "Uptime check: interval",
  uptime_failures: "Uptime check: failures before alert",
  crash_alert: "Crash alert",
  crash_wait_minutes: "Crash alert: wait (minutes)",
};
const KEYS = Object.keys(LABELS) as Key[];

/** The text of each input. No override is an empty text. */
function formValues(config: HealthConfig): Record<Key, string> {
  return Object.fromEntries(KEYS.map((key) => [key, String(config[key] ?? "")])) as Record<Key, string>;
}

export function HealthChecks({ name, config, uptime }: { name: string; config: HealthConfig; uptime: Uptime | null }) {
  const queryClient = useQueryClient();
  const saved = formValues(config);
  const [draft, setDraft] = useState<Record<Key, string> | null>(null);
  const form = draft ?? saved;
  const changed = KEYS.some((key) => form[key] !== saved[key]);
  // The container, its badge and the list change too.
  const refresh = () => queryClient.invalidateQueries({ queryKey: containersQuery.queryKey });

  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/api/containers/{name}/health-config", {
          params: { path: { name } },
          body: form as unknown as HealthConfigIn,
        }),
      ),
    onSuccess: async () => {
      setDraft(null);
      await refresh();
    },
  });
  const check = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/containers/{name}/uptime-check", { params: { path: { name } } })),
    onSuccess: refresh,
  });

  function update(key: Key, value: string) {
    setDraft({ ...form, [key]: value });
    save.reset();
  }

  function onSubmit(event: SubmitEvent) {
    event.preventDefault();
    save.mutate();
  }

  const intervals = config.interval_options.map((item) => ({
    value: item.minutes === null ? "" : String(item.minutes),
    label: item.label,
  }));
  const crashOptions = config.crash_alert_options.map((item) => ({
    value: item.value === null ? "" : String(item.value),
    label: item.label,
  }));

  return (
    <Section title="Health checks">
      <form className="space-y-4" onSubmit={onSubmit}>
        <div className="space-y-3">
          <Field
            label={LABELS.uptime_url}
            inputMode="url"
            placeholder="http://app:8080/health"
            value={form.uptime_url}
            onChange={(event) => {
              update("uptime_url", event.target.value);
            }}
          />
          <SelectField
            label={LABELS.uptime_interval_minutes}
            value={form.uptime_interval_minutes}
            options={intervals}
            onChange={(value) => {
              update("uptime_interval_minutes", value);
            }}
          />
          <Field
            label={LABELS.uptime_failures}
            inputMode="numeric"
            placeholder={config.failures_default_label}
            value={form.uptime_failures}
            onChange={(event) => {
              update("uptime_failures", event.target.value);
            }}
          />
          {config.uptime_url === null ? (
            <p className="text-sm text-muted-foreground">No uptime check. Enter a URL to check the app.</p>
          ) : (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <UptimeResult uptime={uptime} />
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={check.isPending}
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
            value={form.crash_alert}
            options={crashOptions}
            onChange={(value) => {
              update("crash_alert", value);
            }}
          />
          <Field
            label={LABELS.crash_wait_minutes}
            inputMode="numeric"
            placeholder={config.crash_wait_default_label}
            value={form.crash_wait_minutes}
            onChange={(event) => {
              update("crash_wait_minutes", event.target.value);
            }}
          />
        </div>
        <FormError error={save.error} labels={LABELS} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="sm" disabled={!changed || save.isPending}>
            Save
          </Button>
          {changed && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setDraft(null);
                save.reset();
              }}
            >
              Discard
            </Button>
          )}
          {changed && <span className="text-sm font-medium text-warning">Unsaved changes</span>}
          {save.isSuccess && (
            <span role="status" className="text-sm text-muted-foreground">
              Saved.
            </span>
          )}
        </div>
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
