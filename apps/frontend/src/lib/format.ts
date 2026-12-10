export function formatPrice(value: number | null | undefined, currency = "USD"): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const digits = Math.abs(value) >= 1000 ? 2 : Math.abs(value) >= 1 ? 2 : 4;
  return new Intl.NumberFormat("en-US", {
    style: currency === "USD" ? "currency" : "decimal",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

const CURRENCY_PREFIX: Record<string, string> = { EUR: "€", GBP: "£", JPY: "¥", HKD: "HK$", AED: "AED " };

/** Price with its currency: "$210.00", "€193.22", "HK$599.13", "AED 19.37", "3,820.50p" (pence). */
export function formatMoney(value: number | null | undefined, unit = "USD"): string {
  const s = formatPrice(value, unit);
  if (unit === "USD" || unit === "PTS" || s === "—") return s;
  if (unit === "GBX") return s + "p";
  const prefix = CURRENCY_PREFIX[unit];
  return prefix ? (s.startsWith("-") ? "-" + prefix + s.slice(1) : prefix + s) : s + " " + unit;
}

/** Currency to format a price in: index levels are points, not money. */
export function priceUnit(i: { asset_class: string; currency: string }): string {
  return i.asset_class === "index" ? "PTS" : i.currency;
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(value);
}

export function formatCompact(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

/** Signed percent from a fraction: 0.0123 -> "+1.23%". Sign is explicit so colour is never the only cue. */
export function formatPct(fraction: number | null | undefined, digits = 2): string {
  if (fraction == null || !Number.isFinite(fraction)) return "—";
  const pct = fraction * 100;
  const sign = pct > 0 ? "+" : pct < 0 ? "−" : "";
  return `${sign}${Math.abs(pct).toFixed(digits)}%`;
}

export function direction(value: number | null | undefined): "up" | "down" | "flat" {
  if (value == null || value === 0 || !Number.isFinite(value)) return "flat";
  return value > 0 ? "up" : "down";
}

/** Explicit UTC timestamp, e.g. "2026-12-07 14:30 UTC". */
export function formatUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function toUnixSeconds(iso: string): number {
  return Math.floor(new Date(iso).getTime() / 1000);
}

export const TREND_LABELS: Record<string, string> = {
  strong_uptrend: "Strong uptrend",
  uptrend: "Uptrend",
  strong_downtrend: "Strong downtrend",
  downtrend: "Downtrend",
  mixed: "Mixed",
  range_bound: "Range-bound",
  insufficient_data: "Insufficient data",
};

export function daysAgoIso(days: number | null): string | undefined {
  return days == null ? undefined : new Date(Date.now() - days * 86_400_000).toISOString();
}
