// The "Check now" button. Without `group`: the last check time and a button that checks all
// containers. With `group` (a group label): a small button that checks only that app, with the
// progress and the end of its check next to it.
// All buttons are off during a run. The check events of the stream refetch the status.
import { useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import { checkStatusQuery } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/FormError";
import { MutedText } from "@/components/ui/MutedText";
import { RelativeTime } from "@/components/ui/RelativeTime";

const startKey = ["checks", "start"];

export function CheckNow({ group }: { group?: string }) {
  const queryClient = useQueryClient();
  const { data } = useQuery(checkStatusQuery);
  const start = useMutation({
    mutationKey: startKey,
    // The group is a variable, so that the buttons of the other apps see it (useMutationState).
    mutationFn: async (group: string | undefined) =>
      unwrap(await api.POST("/api/checks", { params: { query: group === undefined ? {} : { group } } })),
    onSuccess: (status) => {
      queryClient.setQueryData(checkStatusQuery.queryKey, status);
    },
  });
  // The last start of all "Check now" buttons. Only its app shows the progress.
  const last = useMutationState({ filters: { mutationKey: startKey } }).at(-1);
  const running = data?.running ?? false;
  const button = (
    <Button
      size="sm"
      variant={group === undefined ? "default" : "outline"}
      aria-label={group === undefined ? undefined : `Check now: ${group}`}
      disabled={data === undefined || running || start.isPending}
      onClick={() => {
        start.mutate(group);
      }}
    >
      Check now
    </Button>
  );

  if (group !== undefined) {
    const mine = last?.variables === group && last.status !== "error";
    return (
      <div className="flex flex-col items-end gap-1">
        <div className="flex items-center gap-3 text-sm">
          {mine && (
            <MutedText role="status">
              {running || last.status === "pending" ? (
                "Checking…"
              ) : (
                <>Checked <RelativeTime iso={new Date(last.submittedAt).toISOString()} /></>
              )}
            </MutedText>
          )}
          {button}
        </div>
        <FormError error={start.error} />
      </div>
    );
  }
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="text-muted-foreground">
          {running ? (
            "Checking…"
          ) : (
            <>Last check: {data?.last_run ? <RelativeTime iso={data.last_run} /> : "never"}</>
          )}
        </span>
        {button}
      </div>
      <FormError error={start.error} />
    </div>
  );
}
