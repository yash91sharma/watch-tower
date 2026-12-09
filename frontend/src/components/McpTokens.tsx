// MCP section on the Settings page: show endpoint URL, create one-time Bearer tokens,
// toggle per-token log access, and revoke tokens.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";

import { api, unwrap } from "@/api/client";
import { mcpTokensQuery } from "@/api/queries";
import type { McpTokenItem, McpTokensState } from "@/api/types";
import { Field } from "@/components/Field";
import { FormError } from "@/components/FormError";
import { QueryPending } from "@/components/QueryPending";
import { RelativeTime } from "@/components/RelativeTime";
import { Section } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";

export function McpTokens() {
  const tokens = useQuery(mcpTokensQuery);

  return (
    <Section title="MCP" className="space-y-3">
      {tokens.data === undefined ? <QueryPending error={tokens.error} /> : <McpTokensBody state={tokens.data} />}
    </Section>
  );
}

function McpTokensBody({ state }: { state: McpTokensState }) {
  const queryClient = useQueryClient();
  const allowLogsId = useId();
  const [label, setLabel] = useState("");
  const [allowLogs, setAllowLogs] = useState(false);
  const [createdSecret, setCreatedSecret] = useState<string | null>(null);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);

  const endpointUrl = `${window.location.origin}${state.endpoint_path}`;

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: mcpTokensQuery.queryKey });
  };

  const create = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/mcp-tokens", {
          body: { label, allow_logs: allowLogs },
        }),
      ),
    onSuccess: async (result) => {
      setLabel("");
      setAllowLogs(false);
      setCreatedSecret(result.secret);
      setCopyStatus(null);
      await refresh();
    },
  });

  const toggleLogs = useMutation({
    mutationFn: async ({ item, next }: { item: McpTokenItem; next: boolean }) =>
      unwrap(
        await api.PATCH("/api/mcp-tokens/{token_id}", {
          params: { path: { token_id: item.id } },
          body: { allow_logs: next },
        }),
      ),
    onSuccess: refresh,
  });

  const remove = useMutation({
    mutationFn: async (item: McpTokenItem) => {
      unwrap(
        await api.DELETE("/api/mcp-tokens/{token_id}", {
          params: { path: { token_id: item.id } },
        }),
      );
    },
    onSuccess: refresh,
  });

  function clearErrors() {
    create.reset();
    toggleLogs.reset();
    remove.reset();
  }

  async function copyText(value: string, message: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopyStatus(message);
    } catch {
      setCopyStatus("Copy failed.");
    }
  }

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Connect Open WebUI or AI agents with read-only MCP Streamable HTTP and a Bearer token.
      </p>

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card px-3 py-2 text-sm shadow-xs">
        <code className="break-all text-xs">{endpointUrl}</code>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            void copyText(endpointUrl, "URL copied.");
          }}
        >
          Copy URL
        </Button>
      </div>

      {copyStatus && (
        <p role="status" className="text-sm text-muted-foreground">
          {copyStatus}
        </p>
      )}

      <div className="space-y-2">
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-48 flex-1">
            <Field
              label="Token name"
              value={label}
              onChange={(event) => {
                setLabel(event.target.value);
                clearErrors();
              }}
            />
          </div>
          <Button
            type="button"
            size="sm"
            disabled={create.isPending || label.trim().length === 0}
            onClick={() => {
              clearErrors();
              create.mutate();
            }}
          >
            Create token
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <input
            id={allowLogsId}
            type="checkbox"
            className="size-4 accent-primary"
            checked={allowLogs}
            onChange={(event) => {
              setAllowLogs(event.target.checked);
              clearErrors();
            }}
          />
          <Label htmlFor={allowLogsId} className="font-normal">
            Allow container logs
          </Label>
        </div>
      </div>

      {createdSecret && (
        <div role="status" className="space-y-2 rounded-xl border bg-card p-3 text-sm shadow-xs">
          <p className="font-medium">Copy this token now. Watch Tower will not show it again.</p>
          <code className="block break-all rounded-md bg-muted px-2 py-1.5 text-xs">{createdSecret}</code>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                void copyText(createdSecret, "Token copied.");
              }}
            >
              Copy token
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setCreatedSecret(null);
              }}
            >
              Done
            </Button>
          </div>
        </div>
      )}

      {state.tokens.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No MCP tokens yet. The /mcp endpoint stays off until you create one.
        </p>
      ) : (
        <ul className="divide-y rounded-xl border bg-card text-sm shadow-xs">
          {state.tokens.map((item) => (
            <li key={item.id} className="flex flex-wrap items-center justify-between gap-3 px-3 py-2">
              <div className="space-y-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{item.label}</span>
                  <code className="text-xs text-muted-foreground">{item.token_prefix}…</code>
                  <Badge variant={item.allow_logs ? "success" : "outline"}>
                    {item.allow_logs ? "Logs allowed" : "Metadata only"}
                  </Badge>
                </div>
                <p className="text-xs text-muted-foreground">
                  Added <RelativeTime iso={item.created} />
                  {" · "}
                  {item.last_used ? (
                    <>
                      Last used <RelativeTime iso={item.last_used} />
                    </>
                  ) : (
                    "Never used"
                  )}
                </p>
              </div>
              <div className="flex items-center gap-3">
                <label className="flex items-center gap-1.5 text-xs">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary"
                    aria-label={`Allow logs for ${item.label}`}
                    checked={item.allow_logs}
                    disabled={toggleLogs.isPending}
                    onChange={(event) => {
                      clearErrors();
                      toggleLogs.mutate({ item, next: event.target.checked });
                    }}
                  />
                  <span>Allow logs</span>
                </label>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  aria-label={`Remove ${item.label}`}
                  disabled={remove.isPending}
                  onClick={() => {
                    clearErrors();
                    remove.mutate(item);
                  }}
                >
                  Remove
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}

      <FormError error={create.error ?? toggleLogs.error ?? remove.error} />
    </div>
  );
}
