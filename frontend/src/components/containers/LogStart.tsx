// The line above the first record: load older lines, or why there are none.
import type { LogStart as Start } from "@/api/useLogStream";
import { Button } from "@/components/ui/button";

const TEXTS: Partial<Record<Start, string>> = {
  loading: "Loading older lines…",
  end: "Start of the log",
  full: "The page shows max 10,000 lines. For older lines, use Download.",
};

export function LogStart({ start, onLoad }: { start: Start; onLoad: () => void }) {
  const text = TEXTS[start];
  if (text) return <p className="text-muted-foreground">{text}</p>;
  return (
    <>
      {start === "failed" && <p className="text-destructive">WT cannot load older lines.</p>}
      <Button size="xs" variant="outline" onClick={onLoad}>
        {start === "failed" ? "Try again" : "Load older lines"}
      </Button>
    </>
  );
}
