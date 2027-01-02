// Header notification bell: unread count badge and popover inbox of all sent notifications.
// Opening the popover marks unread notifications as read, but they keep their "new" mark until it
// closes. Users can clear one, or clear all after a confirmation.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, X } from "lucide-react";
import { Popover } from "radix-ui";
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "@/api/client";
import { notificationsQuery } from "@/api/queries";
import type { NotificationOut } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { cn } from "@/lib/utils";

export function NotificationBell() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // The notifications that were unread when the popover opened.
  const [newIds, setNewIds] = useState<ReadonlySet<number>>(new Set());
  const { data } = useQuery(notificationsQuery);
  const unread = data?.unread_count ?? 0;
  const items = data?.items ?? [];
  const refetch = () => void queryClient.invalidateQueries({ queryKey: notificationsQuery.queryKey });

  const markRead = useMutation({
    mutationFn: async () => {
      unwrap(await api.POST("/api/notifications/read"));
    },
    // Also after an error: the open popover needs the current list.
    onSettled: refetch,
  });

  const dismissOne = useMutation({
    mutationFn: async (notificationId: number) => {
      unwrap(
        await api.DELETE("/api/notifications/{notification_id}", {
          params: { path: { notification_id: notificationId } },
        }),
      );
    },
    onSuccess: refetch,
  });

  const clearAll = useMutation({
    mutationFn: async () => {
      unwrap(await api.DELETE("/api/notifications"));
    },
    onSuccess: refetch,
  });

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (next) {
      setNewIds(new Set(items.filter((item) => !item.read).map((item) => item.id)));
      // markRead gets the list again when it ends.
      if (unread > 0) markRead.mutate();
      else refetch();
    }
  }

  const label = unread > 0 ? `Notifications, ${String(unread)} unread` : "Notifications";
  const badgeText = unread > 9 ? "9+" : String(unread);

  return (
    <Popover.Root open={open} onOpenChange={handleOpenChange}>
      <Popover.Trigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={label} title="Notifications" className="relative">
          <Bell aria-hidden />
          {unread > 0 && (
            <span
              aria-hidden
              className="absolute -top-0.5 -right-0.5 flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] leading-4 font-semibold text-primary-foreground"
            >
              {badgeText}
            </span>
          )}
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={8}
          collisionPadding={8}
          aria-label="Notification history"
          className="z-50 flex max-h-[75svh] w-[min(24rem,calc(100vw-1rem))] flex-col rounded-xl border bg-popover text-foreground shadow-popup"
        >
          <div className="flex items-center justify-between gap-2 border-b px-3 py-2.5">
            <h2 className="text-sm font-semibold">Notifications</h2>
            {items.length > 0 && (
              <Button
                type="button"
                variant="ghost"
                size="xs"
                disabled={clearAll.isPending}
                onClick={() => {
                  setConfirming(true);
                }}
              >
                Clear all
              </Button>
            )}
          </div>
          {/* In the popover, so that the popover stays open under the dialog. */}
          <ConfirmDialog
            open={confirming}
            title="Clear all notifications?"
            description="This deletes all notifications in the list. You cannot undo it."
            confirmLabel="Clear all"
            onConfirm={() => {
              setConfirming(false);
              clearAll.mutate();
            }}
            onCancel={() => {
              setConfirming(false);
            }}
          />
          {items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted-foreground">No notifications.</p>
          ) : (
            <ul className="divide-y overflow-y-auto">
              {items.map((item) => (
                <NotificationItem
                  key={item.id}
                  item={item}
                  // Not read: it came while the popover is open.
                  isNew={!item.read || newIds.has(item.id)}
                  dismissing={dismissOne.isPending}
                  onOpen={() => {
                    setOpen(false);
                  }}
                  onDismiss={() => {
                    dismissOne.mutate(item.id);
                  }}
                />
              ))}
            </ul>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

interface NotificationItemProps {
  item: NotificationOut;
  isNew: boolean;
  dismissing: boolean;
  onOpen: () => void;
  onDismiss: () => void;
}

function NotificationItem({ item, isNew, dismissing, onOpen, onDismiss }: NotificationItemProps) {
  return (
    <li className="flex items-start gap-2 px-3 py-2.5 text-sm">
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          {isNew && (
            <span className="size-2 shrink-0 rounded-full bg-primary">
              <span className="sr-only">New</span>
            </span>
          )}
          <Badge variant={item.priority === "high" ? "destructive" : "outline"}>{item.kind_label}</Badge>
          <span className="text-xs text-muted-foreground">
            <RelativeTime iso={item.created_at} />
          </span>
        </div>
        <Link to={item.path} onClick={onOpen} className="block space-y-0.5 hover:underline">
          <p className={cn("break-words", isNew && "font-semibold")}>{item.title}</p>
          <p className="text-xs text-muted-foreground break-words">{item.body}</p>
        </Link>
      </div>
      <Button
        type="button"
        variant="ghost"
        size="icon-xs"
        aria-label={`Clear notification ${item.title}`}
        disabled={dismissing}
        onClick={onDismiss}
      >
        <X aria-hidden />
      </Button>
    </li>
  );
}
