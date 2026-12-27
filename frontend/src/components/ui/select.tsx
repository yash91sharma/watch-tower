import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export interface SelectOption<Value extends string = string> {
  value: Value;
  label: string;
}

const SIZES = {
  default: "h-8 rounded-lg px-2 text-sm pointer-coarse:h-11 pointer-coarse:px-3 pointer-coarse:text-base",
  xs: "rounded-md px-1 py-0.5 text-xs pointer-coarse:h-10 pointer-coarse:px-2 pointer-coarse:text-sm",
} as const;

type SelectProps<Value extends string> = Omit<ComponentProps<"select">, "value" | "onChange" | "size" | "children"> & {
  value: Value;
  options: readonly SelectOption<Value>[];
  size?: keyof typeof SIZES;
  onChange: (value: Value) => void;
};

/** A native select. `onChange` gives the value with the type of the options. */
export function Select<Value extends string>({
  options,
  size = "default",
  className,
  onChange,
  ...props
}: SelectProps<Value>) {
  return (
    <select
      className={cn("border bg-background", SIZES[size], className)}
      onChange={(event) => {
        const option = options[event.target.selectedIndex];
        if (option) onChange(option.value);
      }}
      {...props}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}
