import { Caption1, Checkbox, Input, Select, type InputProps, type SelectProps } from "@fluentui/react-components";
import { useEffect, useState, type InputHTMLAttributes } from "react";
import { compareDecimals, normalizeDecimal } from "../data/decimal";
import { choicesFor, displayName, referenceName, type EntityName } from "../data/entities";
import type { FileRef } from "../data/store";

function moneyProblem(text: string, min?: string, max?: string): string {
  if (!text.trim()) return ""; // `required` covers this
  const amount = normalizeDecimal(text);
  if (amount === null) return "Enter an amount such as 1250.50.";
  if (min && compareDecimals(amount, min) < 0) return `Enter ${min} or more.`;
  if (max && compareDecimals(amount, max) > 0) return `Enter ${max} or less.`;
  return "";
}

/** An amount, kept as the text that was typed: number inputs lose digits of large amounts. */
export function MoneyInput({ min, max, ...props }: Omit<InputProps, "min" | "max" | "type"> & { min?: string; max?: string }) {
  return (
    <Input
      {...props}
      inputMode="decimal"
      autoComplete="off"
      onChange={(event, data) => event.currentTarget.setCustomValidity(moneyProblem(data.value, min, max))}
    />
  );
}

/** Lets someone pick a record of another entity. */
export function ReferenceSelect({ entity, defaultValue, ...props }: SelectProps & { entity: EntityName; defaultValue?: string }) {
  const [choices, setChoices] = useState<{ options: { id: string; name: string }[]; more: boolean } | null>(null);
  useEffect(() => {
    let current = true;
    const load = async () => {
      const { items, more } = await choicesFor(entity).catch(() => ({ items: [], more: false }));
      const options = items.map((record) => ({ id: record.id, name: displayName(entity, record) }));
      // Keep what is already chosen, even when it is not among the records that could be listed.
      if (defaultValue && !options.some((o) => o.id === defaultValue)) {
        options.unshift({ id: defaultValue, name: await referenceName(entity, defaultValue) });
      }
      if (current) setChoices({ options, more });
    };
    void load();
    return () => {
      current = false;
    };
  }, [entity, defaultValue]);
  return (
    <>
      <Select {...props} key={choices ? "ready" : "loading"} defaultValue={defaultValue} disabled={!choices}>
        <option value="">Select…</option>
        {choices?.options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </Select>
      {choices?.more && <Caption1>There are too many records to list them all.</Caption1>}
    </>
  );
}

/** A file to upload when the form is saved. An existing file stays unless it is replaced or removed. */
export function FileField({
  current,
  required,
  name,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & { name: string; current?: FileRef | null }) {
  return (
    <>
      <input {...props} type="file" name={name} required={required && !current} />
      {current && <Caption1>{`Current file: ${current.name}`}</Caption1>}
      {current && !required && <Checkbox name={`${name}:remove`} label="Remove the current file" />}
    </>
  );
}
