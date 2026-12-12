// The (i) button of the Health badge: a small popup that tells, for each badge, what it means
// in one sentence. Static help text: the API sends the health and the label of each container.
import { Info } from "lucide-react";
import { Popover } from "radix-ui";

import type { Health } from "@/api/types";
import { HealthBadge } from "@/components/containers/badges";
import { Button } from "@/components/ui/button";

interface BadgeHelp {
  health: Health;
  label: string;
  meaning: string;
}

const GROUPS: { title: string; badges: BadgeHelp[] }[] = [
  {
    title: "With an uptime URL (WT checks the URL)",
    badges: [
      { health: "healthy", label: "Up", meaning: "The last check of the URL passed, so users can open the app." },
      {
        health: "starting",
        label: "Uptime pending",
        meaning: "No check of the URL passed yet, and the failures did not get to the limit.",
      },
      { health: "unhealthy", label: "Down", meaning: "The checks of the URL failed to the limit, and WT sent an alert." },
    ],
  },
  {
    title: "With no uptime URL (Docker healthcheck)",
    badges: [
      { health: "healthy", label: "healthy", meaning: "The Docker healthcheck of the container passes." },
      { health: "starting", label: "starting", meaning: "The Docker healthcheck did not pass yet." },
      { health: "unhealthy", label: "unhealthy", meaning: "The Docker healthcheck fails." },
      {
        health: "none",
        label: "no healthcheck",
        meaning: "The container runs, but no check tells if the app works.",
      },
      { health: "none", label: "not running", meaning: "The container is stopped, so it has no health." },
    ],
  },
];

export function HealthHelp() {
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <Button variant="ghost" size="icon-xs" aria-label="What the health badges mean" title="What the health badges mean">
          <Info aria-hidden />
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          role="dialog"
          aria-label="Health badges"
          align="start"
          sideOffset={4}
          collisionPadding={16}
          className="z-50 w-[min(24rem,calc(100vw-2rem))] space-y-3 rounded-lg border bg-popover p-4 text-sm font-normal shadow-popup"
        >
          <p className="font-medium">Health badges</p>
          {GROUPS.map((group) => (
            <div key={group.title} className="space-y-1.5">
              <p className="text-xs text-muted-foreground">{group.title}</p>
              <ul className="space-y-1.5">
                {group.badges.map((badge) => (
                  <li key={badge.label} className="grid grid-cols-[7rem_1fr] items-start gap-2">
                    <HealthBadge health={badge.health} label={badge.label} />
                    <span>{badge.meaning}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
