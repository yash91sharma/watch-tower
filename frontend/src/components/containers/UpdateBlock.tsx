// The current update of a container. Summary and release notes show as plain text only
// (React escapes them; never use them as HTML).
import type { Status, Update } from "@/api/types";
import { SeverityBadge } from "@/components/containers/badges";
import { DetailList } from "@/components/ui/DetailList";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";

export function UpdateBlock({ update, status }: { update: Update | null; status: Status }) {
  return (
    <Section title="Update">
      {update === null ? (
        <MutedText>
          {/* Status "update" with no row: the repo is known, but no check made the notes yet. */}
          {status === "update"
            ? "A new version is available. The next check gets the release notes."
            : `No update. Status: ${status}.`}
        </MutedText>
      ) : (
        <>
          <DetailList
            items={[
              { term: "Running", value: update.from_version },
              { term: "Latest", value: update.to_version },
              { term: "Severity", value: <SeverityBadge severity={update.severity} /> },
              ...(update.severity_reason ? [{ term: "Reason", value: update.severity_reason }] : []),
            ]}
          />
          {update.summary && <p className="text-sm">{update.summary}</p>}
          {update.summary_status === "failed" && (
            <MutedText>Update available - summary not available.</MutedText>
          )}
          <pre
            data-testid="release-notes"
            className="max-h-96 overflow-auto rounded-lg border bg-muted/50 p-3 font-mono text-xs whitespace-pre-wrap"
          >
            {update.release_notes}
          </pre>
        </>
      )}
    </Section>
  );
}
