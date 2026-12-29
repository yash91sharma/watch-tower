// The current update of a container. The page shows the running version above it.
// Summary and release notes show as plain text only (React escapes them; never use them as HTML).
import { Link } from "react-router";

import type { Status, Update } from "@/api/types";
import { SeverityBadge } from "@/components/containers/badges";
import { ReleaseLink } from "@/components/containers/ReleaseLink";
import { RELEASE_SOURCE_ID } from "@/components/containers/releaseSourceId";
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
  /** Opens the "Release source" section, before the link goes to it. */
  onAddSource: () => void;
}

export function UpdateBlock({ update, latestUrl, status, statusDetail, onAddSource }: UpdateBlockProps) {
  return (
    <Section title="Update">
      {update === null ? (
        <NoUpdate status={status} statusDetail={statusDetail} onAddSource={onAddSource} />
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

/** The text when there is no update to show. Only "up to date" says that there is no update: else, WT does not know. */
const NO_UPDATE_TEXTS: Record<Status, string> = {
  "up to date": "No update. Status: up to date.",
  // The repo is known, but no check made the notes yet.
  update: "A new version is available. The next check gets the release notes.",
  "no source": "WT does not check this container, because it has no release source.",
  "no check": "WT cannot check this container, because its tag is not a version.",
  "not checked": "WT has no check result for this container yet.",
  error: "The last check failed.",
};

function NoUpdate({ status, statusDetail, onAddSource }: Pick<UpdateBlockProps, "status" | "statusDetail" | "onAddSource">) {
  if (statusDetail !== null) return <MutedText>The last check failed: {statusDetail}</MutedText>;
  return (
    <MutedText>
      {NO_UPDATE_TEXTS[status]}
      {status === "no source" && (
        <>
          {" "}
          <Link to={`#${RELEASE_SOURCE_ID}`} onClick={onAddSource} className="underline underline-offset-4">
            Add a release source
          </Link>
        </>
      )}
    </MutedText>
  );
}
