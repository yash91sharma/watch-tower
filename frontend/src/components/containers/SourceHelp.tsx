// The (i) button of the release source: what URL to enter, with one example for each kind of source.
// Static help text: the API checks the value.
import { InfoPopover } from "@/components/ui/InfoPopover";

const KINDS = [
  { name: "GitHub", use: "The app has releases on GitHub.", example: "https://github.com/immich-app/immich" },
  {
    name: "Docker Hub",
    use: "The app has no GitHub releases. WT reads the image tags.",
    example: "https://hub.docker.com/r/searxng/searxng",
  },
];

export function SourceHelp() {
  return (
    <InfoPopover
      label="What to enter"
      title="What to enter"
      size="icon-sm"
      align="end"
      className="w-[min(22rem,calc(100vw-2rem))]"
    >
      {KINDS.map((kind) => (
        <div key={kind.name} className="space-y-0.5">
          <p>
            <span className="font-medium">{kind.name}:</span> {kind.use}
          </p>
          <code className="block font-mono text-xs break-all text-muted-foreground">{kind.example}</code>
        </div>
      ))}
    </InfoPopover>
  );
}
