// Asks before the admin leaves a page with unsaved changes.
// A link in WT opens a dialog (Stay or Leave). A reload or a close of the tab opens the
// dialog of the browser.
import { useEffect } from "react";
import { useBlocker } from "react-router";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";

export function LeaveGuard({ when }: { when: boolean }) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) => when && currentLocation.pathname !== nextLocation.pathname);

  useEffect(() => {
    if (!when) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", onBeforeUnload);
    };
  }, [when]);

  return (
    <ConfirmDialog
      open={blocker.state === "blocked"}
      title="Leave without saving?"
      description="The changes on this page are not saved. If you leave, you lose them."
      confirmLabel="Leave"
      cancelLabel="Stay"
      onConfirm={() => blocker.proceed?.()}
      onCancel={() => blocker.reset?.()}
    />
  );
}
