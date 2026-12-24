// MCP section on the Settings page: show endpoint URL, create one-time Bearer tokens,
// toggle per-token log access, and revoke tokens.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "@/api/client";
import { mcpTokensQuery } from "@/api/queries";
import type { McpTokenItem, McpTokensState } from "@/api/types";
import { ReauthDialog, useStepUpAction } from "@/components/settings/ReauthDialog";
import { InlineAddForm, SettingsItemRow } from "@/components/settings/SettingsList";
import { CheckboxField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { QueryPending } from "@/components/ui/QueryPending";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { HelpButton } from "@/components/ui/HelpButton";
import { Section } from "@/components/ui/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export function McpTokens() {
  const tokens = useQuery(mcpTokensQuery);

  return (
    <Section title="MCP" level={3} help={<HelpButton title="MCP" help={PART_HELP.mcp} />} className="space-y-3">
      {tokens.data === undefined ? <QueryPending error={tokens.error} /> : <McpTokensBody state={tokens.data} />}
    </Section>
  );
}

function McpTokensBody({ state }: { state: McpTokensState }) {
  const queryClient = useQueryClient();
  const [label, setLabel] = useState("");
  const [allowLogs, setAllowLogs] = useState(false);
  const [createdSecret, setCreatedSecret] = useState<string | null>(null);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);
  const stepUp = useStepUpAction();

  const endpointUrl = `${window.location.origin}${state.endpoint_path}`;
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: mcpTokensQuery.queryKey });
  };

  const create = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/mcp-tokens", { body: { label, allow_logs: allowLogs } })),
    onSuccess: async (result) => {
      setLabel("");
      setAllowLogs(false);
      setCreatedSecret(result.secret);
      setCopyStatus(null);
      await refresh();
    },
    onError: (error) => {
      if (
        stepUp.handleReauth(error, () => {
          create.mutate();
        })
      ) {
        create.reset();
      }
    },
  });

  const toggleLogs = useMutation({
    mutationFn: async ({ item, next }: { item: McpTokenItem; next: boolean }) =>
      unwrap(await api.PATCH("/api/mcp-tokens/{token_id}", { params: { path: { token_id: item.id } }, body: { allow_logs: next } })),
    onSuccess: refresh,
    onError: (error, variables) => {
      if (
        stepUp.handleReauth(error, () => {
          toggleLogs.mutate(variables);
        })
      ) {
        toggleLogs.reset();
      }
    },
  });

  const remove = useMutation({
    mutationFn: async (item: McpTokenItem) => {
      unwrap(await api.DELETE("/api/mcp-tokens/{token_id}", { params: { path: { token_id: item.id } } }));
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
        <Button type="button" variant="outline" size="sm" onClick={() => void copyText(endpointUrl, "URL copied.")}>
          Copy URL
        </Button>
      </div>

      {copyStatus && (
        <p role="status" className="text-sm text-muted-foreground">
          {copyStatus}
        </p>
      )}

      <div className="space-y-2">
        <InlineAddForm
          label="Token name"
          value={label}
          actionLabel="Create token"
          pending={create.isPending}
          onChange={(next) => {
            setLabel(next);
            clearErrors();
          }}
          onSubmit={() => {
            clearErrors();
            create.mutate();
          }}
        />
        <CheckboxField
          label="Allow container logs"
          checked={allowLogs}
          onChange={(next) => {
            setAllowLogs(next);
            clearErrors();
          }}
        />
      </div>

      {createdSecret && (
        <div role="status" className="space-y-2 rounded-xl border bg-card p-3 text-sm shadow-xs">
          <p className="font-medium">Copy this token now. Watch Tower will not show it again.</p>
          <code className="block break-all rounded-md bg-muted px-2 py-1.5 text-xs">{createdSecret}</code>
          <div className="flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" onClick={() => void copyText(createdSecret, "Token copied.")}>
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
            <SettingsItemRow
              key={item.id}
              label={item.label}
              created={item.created}
              lastUsed={item.last_used}
              meta={
                <>
                  <code className="text-xs text-muted-foreground">{item.token_prefix}…</code>
                  <Badge variant={item.allow_logs ? "success" : "outline"}>
                    {item.allow_logs ? "Logs allowed" : "Metadata only"}
                  </Badge>
                </>
              }
              actions={
                <label className="flex items-center gap-1.5 text-xs">
                  <input
                    type="checkbox"
                    className="size-4 accent-primary pointer-coarse:size-5"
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
              }
              removing={remove.isPending}
              onRemove={() => {
                clearErrors();
                remove.mutate(item);
              }}
            />
          ))}
        </ul>
      )}

      <FormError error={create.error ?? toggleLogs.error ?? remove.error} />
      <ReauthDialog {...stepUp.dialogProps} />
    </div>
  );
}
