// The end of a form over saved values: the error, Save, Discard and the state of the form.
// It is the last part of the page, so that it stays at the bottom of the window on all of the page. On a phone it
// stays above the bottom tab bar.
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/FormError";
import { MutedText } from "@/components/ui/MutedText";

interface SaveBarProps {
  /** The id of the form: the buttons are not in it. */
  form: string;
  error: Error | null;
  /** The label of each field, for the field errors of the API. */
  labels: Record<string, string>;
  /** The form has unsaved changes. */
  changed: boolean;
  saving: boolean;
  saved: boolean;
  onDiscard: () => void;
}

export function SaveBar({ form, error, labels, changed, saving, saved, onDiscard }: SaveBarProps) {
  return (
    <div className="sticky bottom-0 z-10 -mx-4 space-y-2 border-t bg-background/95 px-4 py-3 backdrop-blur max-md:bottom-tabbar">
      <FormError error={error} labels={labels} />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" form={form} disabled={!changed || saving}>
          Save
        </Button>
        {changed && (
          <>
            <Button type="button" variant="ghost" onClick={onDiscard}>
              Discard
            </Button>
            <span className="text-sm font-medium text-warning">Unsaved changes</span>
          </>
        )}
        {saved && <MutedText role="status">Saved.</MutedText>}
      </div>
    </div>
  );
}
