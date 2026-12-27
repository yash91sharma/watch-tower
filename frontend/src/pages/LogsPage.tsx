// The live log of a container, with search and a level filter (in the browser). A scroll to the
// start of the log loads older lines.
// The controls are in one toolbar above the log. The legend of the log is the level filter.
// With ?since=...&until=... in the URL, the page shows only the lines of that time window, with
// no follow (for example from an error type).
import { useQuery } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Download } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";

import { containerQuery } from "@/api/queries";
import { useLogStream } from "@/api/useLogStream";
import { Breadcrumb } from "@/components/ui/Breadcrumb";
import { FormError } from "@/components/ui/FormError";
import { LogLegend } from "@/components/containers/LogLegend";
import { LogStart } from "@/components/containers/LogStart";
import { LogView } from "@/components/containers/LogView";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useDownload } from "@/lib/download";
import { countLevels, groupLines, type LevelGroup, matchingGroups } from "@/lib/logs";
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
  const { lines, error, start, loadOlder } = useLogStream(name, range);
  const [hidden, setHidden] = useState<ReadonlySet<LevelGroup>>(new Set());
  const allGroups = useMemo(() => groupLines(lines), [lines]);
  const counts = useMemo(() => countLevels(allGroups), [allGroups]);
  const groups = useMemo(() => allGroups.filter(({ line }) => !hidden.has(line.group)), [allGroups, hidden]);
  // The container: its API error (for example "No container") says why the log stops.
  const { error: containerError } = useQuery(containerQuery(name));
  const [query, setQuery] = useState("");
  const [onlyMatches, setOnlyMatches] = useState(false);
  // The line id of the current match. The position changes when older lines come or old lines go.
  const [matchId, setMatchId] = useState<number | null>(null);
  const download = useDownload(`/api/containers/${encodeURIComponent(name)}/logs.txt`, `${name}.log`);

  const matches = useMemo(() => matchingGroups(groups, query), [groups, query]);
  // If the current match is not in the list now (dropped, or its level is hidden), take the next one.
  const next = matchId === null ? 0 : matches.findIndex(({ line }) => line.id >= matchId);
  const current = next === -1 ? Math.max(matches.length - 1, 0) : next;

  const move = (step: number) => {
    setMatchId(matches[(current + step + matches.length) % matches.length]?.line.id ?? null);
  };

  function toggleLevel(group: LevelGroup) {
    const next = new Set(hidden);
    if (!next.delete(group)) next.add(group);
    setHidden(next);
  }

  return (
    <div className="space-y-3">
      <Breadcrumb
        crumbs={[{ label: "Apps", to: "/apps" }, { label: name, to: containerPath(name) }, { label: "Logs" }]}
      />
      <h1 className="text-xl font-semibold break-all">Logs: {name}</h1>
      {/* One row: search, the view toggle, then the download at the end. */}
      <div role="toolbar" aria-label="Log controls" className="flex flex-wrap items-center gap-2 text-sm">
        <LogSearch
          query={query}
          onQueryChange={(value) => {
            setQuery(value);
            setMatchId(matchingGroups(groups, value)[0]?.line.id ?? null);
          }}
          matchCount={matches.length}
          current={current}
          onMove={move}
        />
        <span aria-hidden className="mx-1 h-5 w-px bg-border max-sm:hidden" />
        <Toggle label="Only matches" pressed={onlyMatches} onChange={setOnlyMatches} />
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
        <p className="text-sm text-muted-foreground">
          Lines from {formatTime(range.since)} to {formatTime(range.until)}.{" "}
          <Link className="underline" to={containerLogsPath(name)}>
            Show the live log
          </Link>
        </p>
      )}
      <FormError error={containerError ?? download.error ?? error} />
      <LogView
        groups={onlyMatches && query ? matches : groups}
        legend={<LogLegend counts={counts} hidden={hidden} onToggle={toggleLevel} />}
        query={query}
        currentId={matches[current]?.line.id ?? null}
        start={range || lines.length === 0 ? null : <LogStart start={start} onLoad={loadOlder} />}
        // After an error, only the button tries again.
        onStart={range || start !== "more" ? undefined : loadOlder}
        emptyText={lines.length > 0 ? "No lines to show. Change the levels or the search." : null}
      />
    </div>
  );
}

// The search input, the match count and the buttons to go to the previous or next match.
// Keys in the input: Enter = next match, Shift+Enter = previous match, Escape = clear.
function LogSearch({
  query,
  onQueryChange,
  matchCount,
  current,
  onMove,
}: {
  query: string;
  onQueryChange: (query: string) => void;
  matchCount: number;
  current: number;
  onMove: (step: number) => void;
}) {
  const lastCompositionEndAt = useRef<number | null>(null);
  return (
    <>
      <Input
        aria-label="Search"
        type="search"
        placeholder="Search"
        className="w-48"
        value={query}
        onChange={(event) => {
          onQueryChange(event.target.value);
        }}
        onCompositionEnd={(event) => {
          lastCompositionEndAt.current = event.timeStamp;
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            const justEnded =
              lastCompositionEndAt.current !== null && Math.abs(event.timeStamp - lastCompositionEndAt.current) < 50;
            if (event.nativeEvent.isComposing || justEnded) return;
            onMove(event.shiftKey ? -1 : 1);
          } else if (event.key === "Escape") {
            event.preventDefault();
            onQueryChange("");
          }
        }}
      />
      {query && (
        <span aria-live="polite" className="text-muted-foreground">
          {matchCount === 0 ? "No match" : `${String(current + 1)} of ${String(matchCount)}`}
        </span>
      )}
      <Button
        size="icon-sm"
        variant="outline"
        aria-label="Previous match"
        title="Previous match (Shift+Enter)"
        disabled={matchCount === 0}
        onClick={() => {
          onMove(-1);
        }}
      >
        <ChevronUp aria-hidden />
      </Button>
      <Button
        size="icon-sm"
        variant="outline"
        aria-label="Next match"
        title="Next match (Enter)"
        disabled={matchCount === 0}
        onClick={() => {
          onMove(1);
        }}
      >
        <ChevronDown aria-hidden />
      </Button>
    </>
  );
}

/** An on/off button. It has the filled look when it is on. */
function Toggle({ label, pressed, onChange }: { label: string; pressed: boolean; onChange: (pressed: boolean) => void }) {
  return (
    <Button
      size="sm"
      variant={pressed ? "secondary" : "outline"}
      aria-pressed={pressed}
      className="aria-pressed:border-primary/40"
      onClick={() => {
        onChange(!pressed);
      }}
    >
      {label}
    </Button>
  );
}
