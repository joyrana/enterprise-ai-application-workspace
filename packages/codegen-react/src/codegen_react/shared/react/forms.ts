import { useState, type FormEvent } from "react";
import type { Values } from "./data/store";

/**
 * Reads the named fields of a form. For a file: the chosen file, null to remove the stored one, or
 * undefined to leave it alone.
 */
export function formValues(form: HTMLFormElement, names: readonly string[]): Values {
  const values: Values = {};
  for (const name of names) {
    const control = form.elements.namedItem(name);
    if (control instanceof HTMLInputElement && control.type === "checkbox") values[name] = control.checked;
    else if (control instanceof HTMLInputElement && control.type === "file") {
      const remove = form.elements.namedItem(`${name}:remove`);
      const removed = remove instanceof HTMLInputElement && remove.checked;
      values[name] = control.files?.[0] ?? (removed ? null : undefined);
    } else if (control && "value" in control) values[name] = control.value;
  }
  return values;
}

/**
 * Form state for a generated form: the browser checks the constraints from the specification
 * (required, min, max, lengths, pattern); invalid fields get their message shown by Fluent Field.
 * Forms bound to an entity pass `save`, which stores the record (see src/data); its errors are shown.
 */
export function useFormState(options: { save?: (form: HTMLFormElement) => Promise<void> } = {}) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saves, setSaves] = useState(0); // part of the form's key, so it starts empty after a save

  const onSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving) return; // a double click must not save twice
    const form = event.currentTarget;
    const next: Record<string, string> = {};
    for (const element of Array.from(form.elements)) {
      if (
        (element instanceof HTMLInputElement ||
          element instanceof HTMLSelectElement ||
          element instanceof HTMLTextAreaElement) &&
        element.name &&
        !element.validity.valid
      ) {
        next[element.name] = element.validationMessage;
      }
    }
    setErrors(next);
    setSaveError(null);
    setSubmitted(false);
    if (Object.keys(next).length > 0) return;
    if (options.save) {
      setSaving(true);
      try {
        await options.save(form);
        setSaves((n) => n + 1);
      } catch (error) {
        setSaveError(error instanceof Error ? error.message : "Saving failed.");
        return;
      } finally {
        setSaving(false);
      }
    }
    setSubmitted(true);
  };

  return { errors, submitted, saveError, saving, saves, onSubmit };
}
