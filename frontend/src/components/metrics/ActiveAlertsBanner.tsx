// Active resource anomaly banners at the top of the Overview page.
import { AlertTriangle } from "lucide-react";
import { Link } from "react-router";

import type { ResourceAlert } from "@/api/types";
import { RelativeTime } from "@/components/ui/RelativeTime";
import { cn } from "@/lib/utils";

export function ActiveAlertsBanner({ alerts }: { alerts: ResourceAlert[] }) {
  if (alerts.length === 0) return null;
  return (
    <section aria-label="Active alerts" className="space-y-2">
      {alerts.map((alert) => {
        const critical = alert.severity === "critical";
        return (
          <div
            key={alert.id}
            role="status"
            className={cn(
              "flex items-start gap-3 rounded-xl border px-4 py-3 text-sm shadow-xs",
              critical
                ? "border-destructive/30 bg-destructive-muted text-destructive"
                : "border-warning/30 bg-warning-muted text-warning",
            )}
          >
            <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-semibold">{alert.title}</p>
                <span className="text-xs opacity-90">
                  Started <RelativeTime iso={alert.started_at} />
                </span>
              </div>
              <p className="break-words">{alert.message}</p>
              <p className="text-xs opacity-90 break-words">
                {alert.detail}
                {alert.path && (
                  <>
                    {" "}
                    <Link to={alert.path} className="font-medium underline underline-offset-4">
                      Inspect {alert.container_name}
                    </Link>
                  </>
                )}
              </p>
            </div>
          </div>
        );
      })}
    </section>
  );
}
