import type { AbstractControl, FormGroup, ValidatorFn } from "@angular/forms";
import { compareDecimals, normalizeDecimal } from "./data/decimal";

/** An exact amount, optionally within limits. It stays text: numbers lose digits of large amounts. */
export function money(min?: string, max?: string): ValidatorFn {
  return (control) => {
    const text = String(control.value ?? "").trim();
    if (!text) return null; // `required` covers this
    const amount = normalizeDecimal(text);
    if (amount === null) return { money: true };
    if (min !== undefined && compareDecimals(amount, min) < 0) return { min: { min } };
    if (max !== undefined && compareDecimals(amount, max) > 0) return { max: { max } };
    return null;
  };
}

/** The message mat-error shows for an invalid control (rules come from the specification). */
export function errorText(control: AbstractControl | null): string {
  const errors = control?.errors;
  if (!errors) return "";
  if (errors["required"]) return "This field is required.";
  if (errors["money"]) return "Enter an amount such as 1250.50.";
  if (errors["min"]) return `Enter ${errors["min"].min} or more.`;
  if (errors["max"]) return `Enter ${errors["max"].max} or less.`;
  if (errors["minlength"]) return `Enter at least ${errors["minlength"].requiredLength} characters.`;
  if (errors["maxlength"]) return `Enter at most ${errors["maxlength"].requiredLength} characters.`;
  if (errors["pattern"]) return "Use the expected format.";
  return "Check this value.";
}

export function invalidLabels(form: FormGroup, labels: Record<string, string>): string[] {
  return Object.entries(form.controls)
    .filter(([, control]) => control.invalid)
    .map(([name]) => labels[name] ?? name);
}

export function fixText(count: number): string {
  return `Fix ${count} field(s)`;
}

export function joinLabels(labels: readonly string[]): string {
  return " " + labels.join(", ");
}
