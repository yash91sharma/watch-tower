// Header notification bell: unread count badge and popover inbox of all sent notifications.
// Opening the popover marks unread notifications as read. Users can clear one or clear all.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, X } from "lucide-react";
import { Popover } from "radix-ui";
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "@/api/client";
import { notificationsQuery } from "@/api/queries";
import { RelativeTime } from "@/components/RelativeTime";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export function NotificationBell() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data } = useQuery(notificationsQuery);
  const unread = data?.unread_count ?? 0;
  const items = data?.items ?? [];

  const markRead = useMutation({
    mutationFn: async () => {
      unwrap(await api.POST("/api/notifications/read"));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: notificationsQuery.queryKey });
    },
  });

  const dismissOne = useMutation({
    mutationFn: async (notificationId: number) => {
      unwrap(
        await api.DELETE("/api/notifications/{notification_id}", {
          params: { path: { notification_id: notificationId } },
        }),
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: notificationsQuery.queryKey });
    },
  });

  const clearAll = useMutation({
    mutationFn: async () => {
      unwrap(await api.DELETE("/api/notifications"));
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: notificationsQuery.queryKey });
    },
  });

  function handleOpenChange(next: boolean) {
    setOpen(next);
    if (next) {
      void queryClient.invalidateQueries({ queryKey: notificationsQuery.queryKey });
      if (unread > 0) {
        markRead.mutate();
      }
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
          className="z-50 flex max-h-[75svh] w-[min(24rem,calc(100vw-1rem))] flex-col rounded-xl border bg-card text-foreground shadow-lg"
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
                  clearAll.mutate();
                }}
              >
                Clear all
              </Button>
            )}
          </div>
          {items.length === 0 ? (
            <p className="px-3 py-6 text-center text-sm text-muted-foreground">No notifications.</p>
          ) : (
            <ul className="divide-y overflow-y-auto">
              {items.map((item) => (
                <li key={item.id} className="flex items-start gap-2 px-3 py-2.5 text-sm">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={item.priority === "high" ? "destructive" : "outline"}>{item.kind_label}</Badge>
                      <span className="text-xs text-muted-foreground">
                        <RelativeTime iso={item.created_at} />
                      </span>
                    </div>
                    <Link
                      to={item.path}
                      onClick={() => {
                        setOpen(false);
                      }}
                      className="block space-y-0.5 hover:underline"
                    >
                      <p className="font-medium break-words">{item.title}</p>
                      <p className="text-xs text-muted-foreground break-words">{item.body}</p>
                    </Link>
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`Clear notification ${item.title}`}
                    disabled={dismissOne.isPending}
                    onClick={() => {
                      dismissOne.mutate(item.id);
                    }}
                  >
                    <X aria-hidden />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
