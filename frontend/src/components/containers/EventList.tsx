// The events of a container in the last 30 days, with the result of each update.
import type { ContainerDetail } from "@/api/types";
import { MutedText } from "@/components/ui/MutedText";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { Section } from "@/components/ui/Section";
import { cn } from "@/lib/utils";

export function EventList({ events }: { events: ContainerDetail["events"] }) {
  return (
    <Section title="Events (last 30 days)">
      {events.length === 0 ? (
        <MutedText>No events in the last 30 days.</MutedText>
      ) : (
        // An app can have many events: a limit on the height keeps the next sections near.
        <ul className="max-h-60 space-y-1 overflow-y-auto text-sm">
          {events.map((event) => (
            <li key={`${event.time}-${event.kind}`}>
              <RelativeTime iso={event.time} exact />: {event.label}
              {event.impact_label && (
                <>
                  {" · "}
                  <span className={cn(event.impact_worse && "font-medium text-destructive")}>{event.impact_label}</span>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
