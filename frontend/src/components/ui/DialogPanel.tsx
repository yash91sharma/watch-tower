// The content of a dialog: a header with the title, the description and the X, which stays at the
// top, and a body that scrolls. Use it in a Radix Dialog.Root.
import { X } from "lucide-react";
import { Dialog } from "radix-ui";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface DialogPanelProps {
  title: string;
  description: string;
  /** The width of the dialog. */
  className: string;
  children: ReactNode;
}

export function DialogPanel({ title, description, className, children }: DialogPanelProps) {
  return (
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-40 bg-black/40" />
      <Dialog.Content
        className={cn(
          "fixed top-1/2 left-1/2 z-50 flex max-h-[85svh] -translate-x-1/2 -translate-y-1/2 flex-col rounded-xl border bg-popover shadow-popup",
          className,
        )}
      >
        <div className="flex items-start gap-3 border-b p-5 pb-4">
          <div className="flex-1 space-y-1">
            <Dialog.Title className="text-lg font-semibold">{title}</Dialog.Title>
            <Dialog.Description className="text-sm text-muted-foreground">{description}</Dialog.Description>
          </div>
          <Dialog.Close asChild>
            <Button variant="ghost" size="icon-sm" aria-label="Close" title="Close">
              <X aria-hidden />
            </Button>
          </Dialog.Close>
        </div>
        <div className="space-y-4 overflow-y-auto p-5 pt-4">{children}</div>
      </Dialog.Content>
    </Dialog.Portal>
  );
}
