// The release source of a container: show it, confirm it, or edit it.
// A saved edit is confirmed. An empty value clears the source.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type SubmitEvent } from "react";

import { api, unwrap } from "@/api/client";
import { showSavedContainer } from "@/api/queries";
import { RELEASE_SOURCE_ID } from "@/components/containers/releaseSourceId";
import { SourceHelp } from "@/components/containers/SourceHelp";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/Field";
import { FormError } from "@/components/ui/FormError";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";

interface ReleaseSourceProps {
  name: string;
  source: string | null;
  confirmed: boolean;
  /** Tells the page if the form has unsaved changes. */
  onChangedChange: (changed: boolean) => void;
}

export function ReleaseSource({ name, source, confirmed, onChangedChange }: ReleaseSourceProps) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const changed = editing && value !== (source ?? "");
  useEffect(() => {
    onChangedChange(changed);
  }, [changed, onChangedChange]);

  const save = useMutation({
    mutationFn: async (body: { source: string | null; confirmed: boolean }) =>
      unwrap(await api.PUT("/api/containers/{name}/release-source", { params: { path: { name } }, body })),
    onSuccess: (saved) => {
      showSavedContainer(queryClient, name, saved);
      setEditing(false);
    },
  });

  function onSave(event: SubmitEvent) {
    event.preventDefault();
    save.mutate({ source: value.trim() || null, confirmed: true });
  }

  return (
    <Section id={RELEASE_SOURCE_ID} title="Release source" actions={<SourceHelp />}>
      {editing ? (
        <form className="space-y-3" onSubmit={onSave}>
          <Field
            label="GitHub or Docker Hub URL"
            value={value}
            onChange={setValue}
          />
          <MutedText>Leave it empty to clear the source. WT then does no check.</MutedText>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={save.isPending}>
              Save
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setEditing(false);
                save.reset();
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="break-all">{source ?? "No release source"}</span>
          {/* A value from the image label waits for the admin. No value: nothing to confirm. */}
          {!confirmed && source !== null && (
            <>
              <Badge variant="outline">not confirmed</Badge>
              <Button
                size="sm"
                disabled={save.isPending}
                onClick={() => {
                  save.mutate({ source, confirmed: true });
                }}
              >
                Confirm
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setValue(source ?? "");
              save.reset();
              setEditing(true);
            }}
          >
            Edit
          </Button>
        </div>
      )}
      <FormError error={save.error} />
    </Section>
  );
}
