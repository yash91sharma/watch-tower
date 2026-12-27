// The (i) button of the Overview: for each VM tile, what the value is, how to read it and why it
// matters on a home-lab server. Static help text: the values and labels come from the API.
import { Info } from "lucide-react";
import { Dialog } from "radix-ui";

import { Button } from "@/components/ui/button";
import { DetailList } from "@/components/ui/DetailList";
import { DialogPanel } from "@/components/ui/DialogPanel";

interface HelpItem {
  /** The tile title on the Overview. */
  title: string;
  what: string;
  /** What a normal value is, and when to look closer. */
  read: string;
  why: string;
}

const HELP: HelpItem[] = [
  {
    title: "CPU",
    what: "How busy the VM CPU cores are, as a percent of all cores.",
    read: "Short peaks are normal; above 80% for a long time means that an app uses too much CPU or the VM needs more cores.",
    why: "A CPU that is always full makes every app on the server slow.",
  },
  {
    title: "Memory",
    what: "The memory that apps use in the VM, without the cache that Linux can free.",
    read: "Near 100%, with swap that goes up, means that the VM needs more memory.",
    why: "When memory is full, Linux stops (kills) apps with no warning.",
  },
  {
    title: "Swap",
    what: "The disk space that Linux uses for memory that does not fit in RAM.",
    read: "A small, steady value is normal; a value that goes up means that the VM has too little memory.",
    why: "Apps that use swap become slow, because a disk is much slower than RAM.",
  },
  {
    title: "Disk",
    what: "The used space on the VM disk that holds the images, containers and volumes.",
    read: "Above 85%, remove old images and build cache (docker system prune).",
    why: "A full disk stops apps and can corrupt databases.",
  },
  {
    title: "Disk I/O",
    what: "The data that the VM reads from and writes to its disks, per second.",
    read: "Peaks during starts, backups and updates are normal; a high write rate that does not stop is often an app that writes too many logs.",
    why: "Too much disk I/O makes all apps slow and wears out SSDs.",
  },
  {
    title: "Network",
    what: "The data that all containers receive (in) and send (out), per second.",
    read: "Short peaks from downloads and streams are normal; a high out value that you do not expect means that an app sends data.",
    why: "An upload that you do not expect can be a bad backup job or an app that an attacker controls.",
  },
  {
    title: "Load",
    what: "The number of processes that run or wait, as an average over 1, 5 and 15 minutes.",
    read: "A value above the number of cores means that processes wait.",
    why: "High load with low CPU often points to a slow or failing disk.",
  },
  {
    title: "Uptime",
    what: "The time since the VM last started.",
    read: "A low value that you do not expect means that the VM or the Mac restarted.",
    why: "Restarts that you did not plan can show power, crash or update problems.",
  },
];

const TERMS: { key: "what" | "read" | "why"; term: string }[] = [
  { key: "what", term: "What" },
  { key: "read", term: "Read" },
  { key: "why", term: "Why" },
];

export function MetricsHelp() {
  return (
    <Dialog.Root>
      <Dialog.Trigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label="What the metrics mean" title="What the metrics mean">
          <Info aria-hidden />
        </Button>
      </Dialog.Trigger>
      <DialogPanel
        title="How to read the metrics"
        description="The values are for the Docker VM (on OrbStack, the OrbStack VM), not the Mac."
        className="w-[min(42rem,calc(100vw-2rem))]"
      >
        {HELP.map((item) => (
          <section key={item.title} className="space-y-1 text-sm">
            <h3 className="font-medium">{item.title}</h3>
            <DetailList
              className="gap-x-3 gap-y-1"
              items={TERMS.map(({ key, term }) => ({ term, value: item[key] }))}
            />
          </section>
        ))}
      </DialogPanel>
    </Dialog.Root>
  );
}
