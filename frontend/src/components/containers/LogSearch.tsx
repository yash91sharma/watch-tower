// The search of the log: the state of the search, and its controls (the input, the match count and
// the buttons to go to the previous or next match).
import { ChevronDown, ChevronUp } from "lucide-react";
import { useMemo, useRef, useState, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type LogGroup, matchingGroups } from "@/lib/logs";

// A keyboard with composition (for example Japanese) can send Enter right after the composition ends.
const COMPOSITION_END_MS = 50;

export type LogSearchState = ReturnType<typeof useLogSearch>;

/**
 * The records with the query, and the current match. `newestFirst` (the live log): a search starts
 * at the newest match and Enter goes to the older ones. Else it starts at the first match.
 */
export function useLogSearch(groups: LogGroup[], newestFirst: boolean) {
  const [query, setQuery] = useState("");
  // The line id of the current match. The position changes when older lines come or old lines go.
  const [matchId, setMatchId] = useState<number | null>(null);
  const matches = useMemo(() => matchingGroups(groups, query), [groups, query]);

  // If the current match is not in the list now (dropped, or its level is hidden), take the next one.
  const next = matchId === null ? 0 : matches.findIndex(({ line }) => line.id >= matchId);
  const current = next === -1 ? Math.max(matches.length - 1, 0) : next;

  return {
    query,
    matches,
    /** The position of the current match. */
    current,
    currentId: matches[current]?.line.id ?? null,
    newestFirst,
    search: (value: string) => {
      setQuery(value);
      setMatchId(matchingGroups(groups, value).at(newestFirst ? -1 : 0)?.line.id ?? null);
    },
    /** Go to the next (1) or the previous (-1) match. After the last match comes the first. */
    move: (step: 1 | -1) => {
      setMatchId(matches[(current + step + matches.length) % matches.length]?.line.id ?? null);
    },
  };
}

/** Keys in the input: Enter = the next match (live log: the previous one), Shift+Enter = the other way, Escape = clear. */
export function LogSearch({ state: { query, matches, current, newestFirst, search, move } }: { state: LogSearchState }) {
  const compositionEndAt = useRef<number | null>(null);

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      search("");
    } else if (event.key === "Enter") {
      event.preventDefault();
      const justComposed =
        compositionEndAt.current !== null && Math.abs(event.timeStamp - compositionEndAt.current) < COMPOSITION_END_MS;
      if (!event.nativeEvent.isComposing && !justComposed) move(event.shiftKey === newestFirst ? 1 : -1);
    }
  }

  return (
    <>
      <Input
        aria-label="Search"
        type="search"
        placeholder="Search"
        className="w-48"
        value={query}
        onChange={(event) => {
          search(event.target.value);
        }}
        onCompositionEnd={(event) => {
          compositionEndAt.current = event.timeStamp;
        }}
        onKeyDown={onKeyDown}
      />
      {query && (
        <span aria-live="polite" className="text-muted-foreground">
          {matches.length === 0 ? "No match" : `${String(current + 1)} of ${String(matches.length)}`}
        </span>
      )}
      <Button
        size="icon-sm"
        variant="outline"
        aria-label="Previous match"
        title={`Previous match (${newestFirst ? "Enter" : "Shift+Enter"})`}
        disabled={matches.length === 0}
        onClick={() => {
          move(-1);
        }}
      >
        <ChevronUp aria-hidden />
      </Button>
      <Button
        size="icon-sm"
        variant="outline"
        aria-label="Next match"
        title={`Next match (${newestFirst ? "Shift+Enter" : "Enter"})`}
        disabled={matches.length === 0}
        onClick={() => {
          move(1);
        }}
      >
        <ChevronDown aria-hidden />
      </Button>
    </>
  );
}
