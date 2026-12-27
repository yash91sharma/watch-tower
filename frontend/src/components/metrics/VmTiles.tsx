// The current values of the Docker VM. A value with a percent has a bar.
import type { VmOut } from "@/api/types";
import { Tile } from "@/components/metrics/Tile";
import { MutedText } from "@/components/ui/MutedText";

export function VmTiles({ vm }: { vm: VmOut }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
      <MeterTile title="CPU" value={vm.cpu_label} percent={vm.cpu_percent} />
      <MeterTile
        title="Memory"
        value={vm.mem_label}
        percent={vm.mem_percent}
        detail={`Containers: ${vm.containers_mem_label}`}
      />
      <MeterTile title="Swap" value={vm.swap_label} percent={vm.swap_percent} />
      <MeterTile title="Disk" value={vm.disk_label} percent={vm.disk_percent} />
      <Tile title="Disk I/O" value={vm.disk_io_label} />
      <Tile title="Network" value={vm.network_label} />
      <Tile title="Load (1, 5, 15 min)" value={vm.load_label} />
      <Tile title="Uptime" value={vm.uptime_label} />
    </div>
  );
}

interface MeterTileProps {
  title: string;
  value: string;
  percent: number | null;
  detail?: string;
}

function MeterTile({ title, value, percent, detail }: MeterTileProps) {
  return (
    <Tile title={title} value={value}>
      {percent !== null && (
        <div
          role="meter"
          aria-label={title}
          aria-valuenow={Math.round(percent)}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-1.5 overflow-hidden rounded-full bg-muted"
        >
          <div className="h-full rounded-full bg-series-1" style={{ width: `${String(Math.min(percent, 100))}%` }} />
        </div>
      )}
      {detail && <MutedText small>{detail}</MutedText>}
    </Tile>
  );
}
