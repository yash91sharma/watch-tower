// The Traffic (24 h) section of the Overview. Each tile links to its worst app.
import { Link } from "react-router";

import type { TrafficOverview } from "@/api/types";
import { Tile } from "@/components/metrics/Tile";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";

export function TrafficTiles({ traffic }: { traffic: TrafficOverview }) {
  return (
    <Section title={traffic.title}>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {traffic.tiles.map((tile) => (
          <Tile key={tile.key} role="group" aria-label={tile.label} title={tile.label} value={tile.value_label}>
            {tile.app_label && tile.path && (
              <Link to={tile.path} className="block truncate text-xs underline underline-offset-4">
                {tile.app_label}
              </Link>
            )}
          </Tile>
        ))}
      </div>
      {traffic.least_used_label && <MutedText small>{traffic.least_used_label}</MutedText>}
    </Section>
  );
}
