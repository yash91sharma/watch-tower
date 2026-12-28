// A version with a link to its web page (GitHub release or Docker Hub tag). It opens in a new tab.
import { ExternalLink } from "lucide-react";

export function ReleaseLink({ version, url }: { version: string | null; url: string }) {
  return (
    <a className="inline-flex items-center gap-1 underline underline-offset-4" href={url} target="_blank" rel="noreferrer">
      {version}
      <ExternalLink aria-hidden className="size-3.5 shrink-0" />
    </a>
  );
}
