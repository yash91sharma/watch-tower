// The state of the secrets. Env vars set them, so the page only shows if they are set.
import type { SecretState } from "@/api/types";
import { PART_HELP } from "@/components/settings/settingsHelp";
import { ItemList } from "@/components/settings/SettingsList";
import { Badge } from "@/components/ui/badge";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import { Section } from "@/components/ui/Section";

const LABELS: Record<keyof SecretState, string> = {
  github_token: "GitHub token",
  push_token: "Push token",
  secret_key: "Secret key",
  llm_api_key: "LLM API key",
};

export function SecretRow({ name, secrets }: { name: keyof SecretState; secrets: SecretState }) {
  const label = LABELS[name];
  const state = secrets[name];
  return (
    <div className="flex items-center justify-between gap-2 text-sm">
      <div className="flex items-center gap-1">
        <span className="font-medium">{label}</span>
        <HelpButton title={label} help={PART_HELP[name]} />
      </div>
      <Badge variant={state === "set" ? "success" : "outline"}>{state}</Badge>
    </div>
  );
}

/** All secrets but the LLM API key, which is in the LLM section. */
export function Secrets({ secrets }: { secrets: SecretState }) {
  return (
    <Section title="Secrets" level={3}>
      <MutedText>Env vars set the secrets. Restart WT after a change.</MutedText>
      <ItemList>
        {(["github_token", "push_token", "secret_key"] as const).map((name) => (
          <li key={name} className="px-3 py-2">
            <SecretRow name={name} secrets={secrets} />
          </li>
        ))}
      </ItemList>
    </Section>
  );
}
