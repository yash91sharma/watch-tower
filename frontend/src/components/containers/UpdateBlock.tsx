// The current update of a container. The page shows the running version above it.
// Summary and release notes show as plain text only (React escapes them; never use them as HTML).
import type { Status, Update } from "@/api/types";
import { SeverityBadge } from "@/components/containers/badges";
import { ReleaseLink } from "@/components/containers/ReleaseLink";
import { DetailList } from "@/components/ui/DetailList";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";

interface UpdateBlockProps {
  update: Update | null;
  /** The web page of the latest version. */
  latestUrl: string | null;
  status: Status;
  /** Why the last check failed. */
  statusDetail: string | null;
}

export function UpdateBlock({ update, latestUrl, status, statusDetail }: UpdateBlockProps) {
  return (
    <Section title="Update">
      {update === null ? (
        <MutedText>{noUpdateText(status, statusDetail)}</MutedText>
      ) : (
        <>
          <DetailList
            items={[
              {
                term: "Latest",
                value: latestUrl ? <ReleaseLink version={update.to_version} url={latestUrl} /> : update.to_version,
              },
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

/** The text when there is no update to show. */
function noUpdateText(status: Status, statusDetail: string | null): string {
  // After a failed check, WT does not know if there is an update.
  if (statusDetail !== null) return `The last check failed: ${statusDetail}`;
  // Status "update" with no row: the repo is known, but no check made the notes yet.
  if (status === "update") return "A new version is available. The next check gets the release notes.";
  return `No update. Status: ${status}.`;
}
