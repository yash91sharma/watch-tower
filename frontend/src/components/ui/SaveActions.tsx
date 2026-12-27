// The end of a form over saved values: Save, Discard, and the state of the form.
import { Button, type ButtonSize } from "@/components/ui/button";
import { MutedText } from "@/components/ui/MutedText";

interface SaveActionsProps {
  /** The form has unsaved changes. */
  changed: boolean;
  saving: boolean;
  saved: boolean;
  onDiscard: () => void;
  size?: ButtonSize;
  /** The id of the form, when the buttons are not in it. */
  form?: string;
}

export function SaveActions({ changed, saving, saved, onDiscard, size, form }: SaveActionsProps) {
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button type="submit" size={size} form={form} disabled={!changed || saving}>
        Save
      </Button>
      {changed && (
        <>
          <Button type="button" size={size} variant="ghost" onClick={onDiscard}>
            Discard
          </Button>
          <span className="text-sm font-medium text-warning">Unsaved changes</span>
        </>
      )}
      {saved && <MutedText role="status">Saved.</MutedText>}
    </div>
  );
}
