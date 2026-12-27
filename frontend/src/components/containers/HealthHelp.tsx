// The (i) button of the Health badge: what each badge means, in one sentence.
// Static help text: the API sends the health and the label of each container.
import type { Health } from "@/api/types";
import { HealthBadge } from "@/components/containers/badges";
import { InfoPopover } from "@/components/ui/InfoPopover";
import { MutedText } from "@/components/ui/MutedText";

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
    <InfoPopover label="What the health badges mean" title="Health badges">
      {GROUPS.map((group) => (
        <div key={group.title} className="space-y-1.5">
          <MutedText small>{group.title}</MutedText>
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
    </InfoPopover>
  );
}
