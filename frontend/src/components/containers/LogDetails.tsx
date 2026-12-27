// The details of a record: the full time, the stream, the fields and the original line.
import { useState } from "react";

import { Marked } from "@/components/containers/Marked";
import { Button } from "@/components/ui/button";
import type { LogGroup } from "@/lib/logs";
import { formatFullTime } from "@/lib/time";

export function LogDetails({ group: { line, more }, query }: { group: LogGroup; query: string }) {
  const [copyStatus, setCopyStatus] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText([line, ...more].map((part) => part.text).join("\n"));
      setCopyStatus("Copied.");
    } catch {
      setCopyStatus("Copy failed.");
    }
  }

  const items: [string, string][] = [["Time", formatFullTime(line.time)], ["Stream", line.stream], ...Object.entries(line.fields)];
  return (
    <div data-part="details" className="my-1 space-y-2 rounded-md border bg-card p-2">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3">
        {items.map(([name, value], index) => (
          // A field can have the name "Time" too, so the name is not a key.
          <div key={index} className="contents">
            <dt className="max-w-[20ch] text-muted-foreground">{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {line.text !== line.message && (
        <div>
          <p className="text-muted-foreground">Original line</p>
          <p>
            <Marked text={line.text} query={query} />
          </p>
        </div>
      )}
      <div className="flex items-center gap-2 font-sans">
        <Button size="xs" variant="outline" onClick={() => void copy()}>
          Copy
        </Button>
        <span role="status" className="text-muted-foreground">
          {copyStatus}
        </span>
      </div>
    </div>
  );
}
