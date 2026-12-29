// The inputs of the traffic alerts or the log alerts of an app: each alert on or off, and the numbers that
// replace the Settings preset. An empty number uses the preset: the API gives its value as the placeholder.
import type { AlertConfig } from "@/api/types";
import { type AlertKey, type AlertSpec, type ContainerSettingKey, LABELS } from "@/components/containers/settingFields";
import { ALERT_HELP } from "@/components/containers/settingsHelp";
import { Field, SelectField } from "@/components/ui/Field";
import { HelpButton } from "@/components/ui/HelpButton";
import { MutedText } from "@/components/ui/MutedText";
import type { FormValues } from "@/lib/draftForm";

// An empty text is on: the API saves no value.
const ON_OFF = [
  { value: "", label: "On" },
  { value: "false", label: "Off" },
];

interface AlertFieldsProps {
  alerts: AlertSpec[];
  config: AlertConfig;
  values: FormValues<ContainerSettingKey>;
  onChange: (key: AlertKey, value: string) => void;
}

export function AlertFields({ alerts, config, values, onChange }: AlertFieldsProps) {
  return (
    <>
      {config.note && <MutedText>{config.note}</MutedText>}
      {alerts.map(({ toggle, numbers }) => (
        <div key={toggle} className="space-y-3">
          <SelectField
            label={LABELS[toggle]}
            help={<HelpButton title={LABELS[toggle]} help={ALERT_HELP[toggle]} />}
            value={values[toggle]}
            options={ON_OFF}
            onChange={(value) => {
              onChange(toggle, value);
            }}
          />
          {numbers.map((item) => (
            <Field
              key={item.key}
              label={LABELS[item.key]}
              help={
                <HelpButton
                  title={LABELS[item.key]}
                  help={ALERT_HELP[item.key]}
                  defaultText={config.defaults[item.default]}
                />
              }
              inputMode="decimal"
              placeholder={config.defaults[item.default]}
              value={values[item.key]}
              onChange={(value) => {
                onChange(item.key, value);
              }}
            />
          ))}
        </div>
      ))}
    </>
  );
}
