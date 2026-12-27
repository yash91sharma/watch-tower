// Config export and import. Import: read the file, send it to the dry run, show the
// counts and errors, and import it only after the admin confirms.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, ApiError, unwrap } from "@/api/client";
import { containersQuery, settingsQuery } from "@/api/queries";
import type { ConfigImportBody } from "@/api/types";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { Button } from "@/components/ui/button";
import { FileField } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";
import { useDownload } from "@/lib/download";
import { plural } from "@/lib/utils";

export function ConfigFile() {
  const queryClient = useQueryClient();
  const [fileError, setFileError] = useState<string | null>(null);
  const exportFile = useDownload("/api/config/export", "watch-tower-config.json");
  // A new key empties the file input, so that the same file can be chosen again.
  const [inputKey, setInputKey] = useState(0);

  const importConfig = async (body: ConfigImportBody, dryRun: boolean) =>
    unwrap(await api.POST("/api/config/import", { params: { query: { dry_run: dryRun } }, body }));
  const check = useMutation({ mutationFn: (body: ConfigImportBody) => importConfig(body, true) });
  const save = useMutation({
    mutationFn: (body: ConfigImportBody) => importConfig(body, false),
    onSuccess: async () => {
      done();
      await queryClient.invalidateQueries({ queryKey: settingsQuery.queryKey });
      await queryClient.invalidateQueries({ queryKey: containersQuery.queryKey });
    },
  });

  function done() {
    check.reset();
    setInputKey((key) => key + 1);
  }

  async function readFile(file: File) {
    save.reset();
    check.reset();
    let parsed: unknown;
    try {
      parsed = JSON.parse(await file.text());
    } catch {
      setFileError("The file is not JSON.");
      return;
    }
    setFileError(null);
    check.mutate(parsed);
  }

  const result = check.data;
  const dryRunError =
    result && !result.valid ? new ApiError(422, "The file has errors.", { fields: result.errors }) : null;

  return (
    <Section
      title="Export and import"
      level={3}
      help={<HelpButton title="Export and import" help={PART_HELP.export} />}
      className="space-y-3"
    >
      <MutedText>The file has the settings and the release sources. It has no secrets.</MutedText>
      <Button type="button" variant="outline" size="sm" disabled={exportFile.pending} onClick={exportFile.start}>
        Export
      </Button>
      <FileField
        key={inputKey}
        label="Config file"
        accept="application/json,.json"
        onFile={(file) => void readFile(file)}
      />
      <FormError error={fileError ?? exportFile.error ?? dryRunError ?? check.error ?? save.error} />
      {result?.valid && (
        <div className="space-y-2 text-sm">
          <p>
            {plural(result.settings, "setting", "settings")},{" "}
            {plural(result.containers_added, "new container", "new containers")},{" "}
            {plural(result.containers_updated, "changed container", "changed containers")}.
          </p>
          <div className="flex gap-2">
            <Button
              size="sm"
              disabled={save.isPending}
              onClick={() => {
                save.mutate(check.variables);
              }}
            >
              Import
            </Button>
            <Button size="sm" variant="outline" onClick={done}>
              Cancel
            </Button>
          </div>
        </div>
      )}
      {save.isSuccess && (
        <MutedText role="status">Imported.</MutedText>
      )}
    </Section>
  );
}
