// The (i) button of a setting: what it does, when to change it and why, and its default.
// Static help text: the API sends the values and the default labels.
import { InfoPopover } from "@/components/ui/InfoPopover";
import { MutedText } from "@/components/ui/MutedText";

export interface Help {
  what: string;
  when: string;
  why: string;
}

const TERMS: { key: keyof Help; term: string }[] = [
  { key: "what", term: "What it does" },
  { key: "when", term: "When to change it" },
  { key: "why", term: "Why" },
];

interface HelpButtonProps {
  title: string;
  help: Help;
  /** The last line of the popup, for example "Default: 10 s". */
  defaultText?: string;
}

export function HelpButton({ title, help, defaultText }: HelpButtonProps) {
  return (
    <InfoPopover label={`About ${title}`} title={title} className="space-y-2">
      <dl className="space-y-2">
        {TERMS.map(({ key, term }) => (
          <div key={key}>
            <dt className="text-xs text-muted-foreground">{term}</dt>
            <dd>{help[key]}</dd>
          </div>
        ))}
      </dl>
      {defaultText && <MutedText small>{defaultText}</MutedText>}
    </InfoPopover>
  );
}
