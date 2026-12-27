// An (i) button that opens a small popup with help text.
import { Info } from "lucide-react";
import { Popover } from "radix-ui";
import type { ReactNode } from "react";

import { Button, type ButtonSize } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface InfoPopoverProps {
  /** The name of the button. */
  label: string;
  /** The title of the popup. */
  title: string;
  size?: ButtonSize;
  align?: "start" | "end";
  className?: string;
  children: ReactNode;
}

export function InfoPopover({ label, title, size = "icon-xs", align = "start", className, children }: InfoPopoverProps) {
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <Button type="button" variant="ghost" size={size} aria-label={label} title={label}>
          <Info aria-hidden />
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          role="dialog"
          aria-label={title}
          align={align}
          sideOffset={4}
          collisionPadding={16}
          className={cn(
            "z-50 w-[min(24rem,calc(100vw-2rem))] space-y-3 rounded-lg border bg-popover p-4 text-sm font-normal shadow-popup",
            className,
          )}
        >
          <p className="font-medium">{title}</p>
          {children}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
