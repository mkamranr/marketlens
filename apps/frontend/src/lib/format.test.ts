import { describe, expect, it } from "vitest";
import { direction, formatMoney, formatPct, formatPrice, formatUtc, priceUnit, toUnixSeconds } from "./format";

describe("format", () => {
  it("signs percentages explicitly", () => {
    expect(formatPct(0.0123)).toBe("+1.23%");
    expect(formatPct(-0.005)).toBe("−0.50%");
    expect(formatPct(0)).toBe("0.00%");
    expect(formatPct(null)).toBe("—");
  });

  it("formats prices with sensible precision", () => {
    expect(formatPrice(102430.5)).toBe("$102,430.50");
    expect(formatPrice(0.12345)).toBe("$0.1235");
    expect(formatPrice(110.5, "JPY")).toBe("110.50");
    expect(formatPrice(undefined)).toBe("—");
  });

  it("labels non-USD prices with their currency", () => {
    expect(formatMoney(3820.5, "GBX")).toBe("3,820.50p");
    expect(formatMoney(193.22, "EUR")).toBe("€193.22");
    expect(formatMoney(599.13, "HKD")).toBe("HK$599.13");
    expect(formatMoney(19.37, "AED")).toBe("AED 19.37");
    expect(formatMoney(-2.5, "JPY")).toBe("-¥2.50");
    expect(formatMoney(5, "CHF")).toBe("5.00 CHF");
    expect(formatMoney(1941.62, "PTS")).toBe("1,941.62");
    expect(formatMoney(210, "USD")).toBe("$210.00");
    expect(formatMoney(null, "EUR")).toBe("—");
  });

  it("classifies direction", () => {
    expect(direction(1)).toBe("up");
    expect(direction(-1)).toBe("down");
    expect(direction(0)).toBe("flat");
    expect(direction(null)).toBe("flat");
  });

  it("renders explicit UTC timestamps", () => {
    expect(formatUtc("2026-12-07T14:30:00Z")).toBe("2026-12-07 14:30 UTC");
    expect(formatUtc("garbage")).toBe("—");
    expect(toUnixSeconds("1970-01-01T00:01:00Z")).toBe(60);
  });
});

describe("priceUnit", () => {
  it("treats index levels as points", () => {
    expect(priceUnit({ asset_class: "index", currency: "USD" })).toBe("PTS");
    expect(formatPrice(1941.62, priceUnit({ asset_class: "index", currency: "USD" }))).toBe("1,941.62");
    expect(priceUnit({ asset_class: "equity", currency: "USD" })).toBe("USD");
  });
});
