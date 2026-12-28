// MCP section on the Settings page: show endpoint URL, create one-time Bearer tokens,
// toggle per-token log access, and revoke tokens.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap } from "@/api/client";
import { mcpTokensQuery } from "@/api/queries";
import type { McpTokenItem, McpTokensState } from "@/api/types";
import { ReauthDialog, useStepUpAction } from "@/components/settings/ReauthDialog";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { InlineAddForm, ItemList, SettingsItemRow } from "@/components/settings/SettingsList";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { CheckboxField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { QueryPending } from "@/components/ui/QueryPending";
import { Section } from "@/components/ui/Section";
import { useCopy } from "@/lib/clipboard";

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
  const { status: copyStatus, copy, clear: clearCopyStatus } = useCopy();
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
      clearCopyStatus();
      await refresh();
    },
    onError: (error, variables) => {
      stepUp.onError(error, variables, create);
    },
  });

  const toggleLogs = useMutation({
    mutationFn: async ({ item, next }: { item: McpTokenItem; next: boolean }) =>
      unwrap(await api.PATCH("/api/mcp-tokens/{token_id}", { params: { path: { token_id: item.id } }, body: { allow_logs: next } })),
    onSuccess: refresh,
    onError: (error, variables) => {
      stepUp.onError(error, variables, toggleLogs);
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

  return (
    <div className="space-y-3">
      <MutedText>Connect Open WebUI or AI agents with read-only MCP Streamable HTTP and a Bearer token.</MutedText>

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-card px-3 py-2 text-sm shadow-xs">
        <code className="break-all text-xs">{endpointUrl}</code>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => {
            copy(endpointUrl, "URL copied.");
          }}
        >
          Copy URL
        </Button>
      </div>

      {copyStatus && (
        <MutedText role="status">{copyStatus}</MutedText>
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
        <NewToken
          secret={createdSecret}
          onCopy={() => {
            copy(createdSecret, "Token copied.");
          }}
          onDone={() => {
            setCreatedSecret(null);
          }}
        />
      )}

      {state.tokens.length === 0 ? (
        <MutedText>No MCP tokens yet. The /mcp endpoint stays off until you create one.</MutedText>
      ) : (
        <ItemList>
          {state.tokens.map((item) => (
            <TokenRow
              key={item.id}
              item={item}
              saving={toggleLogs.isPending}
              removing={remove.isPending}
              onAllowLogsChange={(next) => {
                clearErrors();
                toggleLogs.mutate({ item, next });
              }}
              onRemove={() => {
                clearErrors();
                remove.mutate(item);
              }}
            />
          ))}
        </ItemList>
      )}

      <FormError error={create.error ?? toggleLogs.error ?? remove.error} />
      <ReauthDialog {...stepUp.dialogProps} />
    </div>
  );
}

/** The new token. The API sends it only one time. */
function NewToken({ secret, onCopy, onDone }: { secret: string; onCopy: () => void; onDone: () => void }) {
  return (
    <div role="status" className="space-y-2 rounded-xl border bg-card p-3 text-sm shadow-xs">
      <p className="font-medium">Copy this token now. Watch Tower will not show it again.</p>
      <code className="block break-all rounded-md bg-muted px-2 py-1.5 text-xs">{secret}</code>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={onCopy}>
          Copy token
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}

interface TokenRowProps {
  item: McpTokenItem;
  saving: boolean;
  removing: boolean;
  onAllowLogsChange: (allow: boolean) => void;
  onRemove: () => void;
}

function TokenRow({ item, saving, removing, onAllowLogsChange, onRemove }: TokenRowProps) {
  return (
    <SettingsItemRow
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
          <Checkbox
            aria-label={`Allow logs for ${item.label}`}
            checked={item.allow_logs}
            disabled={saving}
            onChange={onAllowLogsChange}
          />
          <span>Allow logs</span>
        </label>
      }
      removing={removing}
      removeEffect="Clients with this token stop working. WT cannot show the token again."
      onRemove={onRemove}
    />
  );
}
