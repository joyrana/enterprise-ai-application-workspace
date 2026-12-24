/**
 * Exact decimal text for money. Amounts never become floating-point numbers, because 0.1 + 0.2 is
 * not 0.3 there and large amounts lose their cents.
 */
const DECIMAL = /^([+-]?)(\d+)(?:\.(\d+))?$/;

/** "0125.50" -> "125.50", keeping the decimals as entered. Null when it is not a decimal. */
export function normalizeDecimal(text: string): string | null {
  const match = DECIMAL.exec(text.trim());
  if (!match) return null;
  const whole = (match[2] ?? "0").replace(/^0+(?=\d)/, "");
  const fraction = match[3] ? `.${match[3]}` : "";
  const zero = /^0*$/.test(whole + (match[3] ?? ""));
  return `${match[1] === "-" && !zero ? "-" : ""}${whole}${fraction}`;
}

export function compareDecimals(a: string, b: string): number {
  const scale = Math.max(a.split(".")[1]?.length ?? 0, b.split(".")[1]?.length ?? 0);
  const units = (text: string) => {
    const [whole = "0", fraction = ""] = text.split(".");
    return BigInt(whole + fraction.padEnd(scale, "0"));
  };
  const [x, y] = [units(a), units(b)];
  return x < y ? -1 : x > y ? 1 : 0;
}

/** Groups digits for reading ("1234.50" -> "1,234.50") without converting to a number. */
export function formatDecimal(text: string, locale?: string): string {
  const parts = new Intl.NumberFormat(locale).formatToParts(-1234567.8);
  const symbol = (type: string, fallback: string) => parts.find((p) => p.type === type)?.value ?? fallback;
  const [whole = "0", fraction] = text.replace("-", "").split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, symbol("group", ","));
  return `${text.startsWith("-") ? "-" : ""}${grouped}${fraction ? symbol("decimal", ".") + fraction : ""}`;
}
