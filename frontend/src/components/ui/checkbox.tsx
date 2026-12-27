import type { ComponentProps } from "react";

type CheckboxProps = Omit<ComponentProps<"input">, "type" | "className" | "onChange"> & {
  onChange: (checked: boolean) => void;
};

export function Checkbox({ onChange, ...props }: CheckboxProps) {
  return (
    <input
      type="checkbox"
      className="size-4 accent-primary pointer-coarse:size-5"
      onChange={(event) => {
        onChange(event.target.checked);
      }}
      {...props}
    />
  );
}
