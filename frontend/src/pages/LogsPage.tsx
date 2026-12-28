// The live log of a container, with search and a level filter (in the browser). A scroll to the
// start of the log loads older lines.
// The controls are in one toolbar above the log. The legend of the log is the level filter.
// With ?since=...&until=... in the URL, the page shows only the lines of that time window, with
// no follow (for example from an error type).
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { containerQuery } from "@/api/queries";
import { useLogStream } from "@/api/useLogStream";
import { LogLegend } from "@/components/containers/LogLegend";
import { LogSearch, useLogSearch } from "@/components/containers/LogSearch";
import { LogStart } from "@/components/containers/LogStart";
import { LogView } from "@/components/containers/LogView";
import { Breadcrumb } from "@/components/ui/Breadcrumb";
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/FormError";
import { MutedText } from "@/components/ui/MutedText";
import { useDownload } from "@/lib/download";
import { countLevels, groupLines, type LevelGroup } from "@/lib/logs";
import { usePageTitle } from "@/lib/pageTitle";
import { containerLogsPath, containerPath } from "@/lib/paths";
import { formatTime } from "@/lib/time";

export function LogsPage() {
  const { name = "" } = useParams();
  usePageTitle("Logs", name);
  const [params] = useSearchParams();
  const since = params.get("since");
  const until = params.get("until");
  const range = since && until ? { since, until } : null;
  const { lines, error, retry, start, ended, loadOlder } = useLogStream(name, range);
  const [hidden, setHidden] = useState<ReadonlySet<LevelGroup>>(new Set());
  const allGroups = useMemo(() => groupLines(lines), [lines]);
  const counts = useMemo(() => countLevels(allGroups), [allGroups]);
  const groups = useMemo(() => allGroups.filter(({ line }) => !hidden.has(line.group)), [allGroups, hidden]);
  // The container: its API error (for example "No container") says why the log stops.
  const { error: containerError } = useQuery(containerQuery(name));
  const search = useLogSearch(groups, range === null);
  const [onlyMatches, setOnlyMatches] = useState(false);
  const download = useDownload(`/api/containers/${encodeURIComponent(name)}/logs.txt`, `${name}.log`);

  let emptyText: string | null = null;
  if (lines.length > 0) emptyText = "No lines to show. Change the levels or the search.";
  else if (ended) emptyText = "No lines in this time window. Docker possibly deleted the old lines.";
  else if (range === null && error === null) emptyText = "No log lines yet.";

  function toggleLevel(group: LevelGroup) {
    const next = new Set(hidden);
    if (!next.delete(group)) next.add(group);
    setHidden(next);
  }

  return (
    // On a phone, the log fills the free height, so that its newest line is above the tab bar.
    <div className="space-y-3 max-md:flex max-md:grow max-md:flex-col">
      <Breadcrumb
        crumbs={[{ label: "Apps", to: "/apps" }, { label: name, to: containerPath(name) }, { label: "Logs" }]}
      />
      <h1 className="text-xl font-semibold break-all">Logs: {name}</h1>
      {/* One row: search, the view toggle, then the download at the end. */}
      <div role="toolbar" aria-label="Log controls" className="flex flex-wrap items-center gap-2 text-sm">
        <LogSearch state={search} />
        <span aria-hidden className="mx-1 h-5 w-px bg-border max-sm:hidden" />
        <Toggle label="Only matches" pressed={onlyMatches} disabled={!search.query} onChange={setOnlyMatches} />
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="ml-auto"
          disabled={download.pending}
          onClick={download.start}
        >
          <Download aria-hidden />
          Download
        </Button>
      </div>
      {range && (
        <MutedText>
          Lines from {formatTime(range.since)} to {formatTime(range.until)}.{" "}
          <Link className="underline" to={containerLogsPath(name)}>
            Show the live log
          </Link>
        </MutedText>
      )}
      <FormError error={containerError ?? download.error ?? error} />
      <LogView
        // The key: another time window or the live log starts with no pause and no open rows.
        key={`${name} ${params.toString()}`}
        groups={onlyMatches && search.query ? search.matches : groups}
        legend={<LogLegend counts={counts} hidden={hidden} onToggle={toggleLevel} />}
        live={range === null}
        query={search.query}
        currentId={search.currentId}
        start={range || lines.length === 0 ? null : <LogStart start={start} onLoad={loadOlder} />}
        // After an error, only the button tries again.
        onStart={range || start !== "more" ? undefined : loadOlder}
        emptyText={emptyText}
        onRetry={retry ?? undefined}
      />
    </div>
  );
}

/** An on/off button. It has the filled look when it is on. */
function Toggle({
  label,
  pressed,
  disabled,
  onChange,
}: {
  label: string;
  pressed: boolean;
  disabled: boolean;
  onChange: (pressed: boolean) => void;
}) {
  return (
    <Button
      size="sm"
      variant={pressed ? "secondary" : "outline"}
      aria-pressed={pressed}
      disabled={disabled}
      className="aria-pressed:border-primary/40"
      onClick={() => {
        onChange(!pressed);
      }}
    >
      {label}
    </Button>
  );
}
