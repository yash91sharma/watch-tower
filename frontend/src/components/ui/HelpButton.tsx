// The (i) button of a setting: a small popup that tells what the setting does, when to change it and why,
// and its default. Static help text: the API sends the values and the default labels.
import { Info } from "lucide-react";
import { Popover } from "radix-ui";

import { Button } from "@/components/ui/button";

export interface Help {
  what: string;
  when: string;
  why: string;
}

export function HelpButton({ title, help, defaultLabel }: { title: string; help: Help; defaultLabel?: string }) {
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <Button type="button" variant="ghost" size="icon-xs" aria-label={`About ${title}`} title={`About ${title}`}>
          <Info aria-hidden />
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          role="dialog"
          aria-label={title}
          align="start"
          sideOffset={4}
          collisionPadding={16}
          className="z-50 w-[min(24rem,calc(100vw-2rem))] space-y-2 rounded-lg border bg-popover p-4 text-sm font-normal shadow-popup"
        >
          <p className="font-medium">{title}</p>
          <dl className="space-y-2">
            {(
              [
                ["What it does", help.what],
                ["When to change it", help.when],
                ["Why", help.why],
              ] as const
            ).map(([term, text]) => (
              <div key={term}>
                <dt className="text-xs text-muted-foreground">{term}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
          {defaultLabel && <p className="text-xs text-muted-foreground">Default: {defaultLabel}</p>}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
