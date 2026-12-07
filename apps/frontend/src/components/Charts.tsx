import {
  AreaSeries,
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
  type IChartApi,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";
import { toUnixSeconds } from "../lib/format";
import type { Bar, TechnicalPoint } from "../services/api";

const UP = "#34d399";
const DOWN = "#f87171";

function useChart(height: number, build: (chart: IChartApi) => void, deps: unknown[]) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, {
      autoSize: true,
      height,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#a3acd1", attributionLogo: false },
      grid: { vertLines: { color: "rgba(36,48,94,0.4)" }, horzLines: { color: "rgba(36,48,94,0.4)" } },
      rightPriceScale: { borderColor: "#24305e" },
      timeScale: { borderColor: "#24305e" },
      localization: { timeFormatter: (t: number) => new Date(t * 1000).toISOString().slice(0, 10) + " UTC" },
    });
    build(chart);
    chart.timeScale().fitContent();
    return () => chart.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return ref;
}

export type Overlay = "sma20" | "sma50" | "sma200" | "ema20" | "bollinger";

export const OVERLAY_COLORS: Record<Exclude<Overlay, "bollinger">, string> = {
  sma20: "#fbbf24",
  sma50: "#60a5fa",
  sma200: "#c084fc",
  ema20: "#f472b6",
};

export function PriceChart({ bars, technicals, overlays, height = 420 }: {
  bars: Bar[];
  technicals: TechnicalPoint[];
  overlays: Overlay[];
  height?: number;
}) {
  const ref = useChart(height, (chart) => {
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: UP, downColor: DOWN, borderUpColor: UP, borderDownColor: DOWN, wickUpColor: UP, wickDownColor: DOWN,
    });
    candles.setData(bars.map((b) => ({ time: toUnixSeconds(b.time) as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close })));

    const volume = chart.addSeries(HistogramSeries, { priceScaleId: "volume", priceFormat: { type: "volume" } });
    chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    volume.setData(bars.map((b) => ({
      time: toUnixSeconds(b.time) as UTCTimestamp,
      value: b.volume,
      color: b.close >= b.open ? "rgba(52,211,153,0.35)" : "rgba(248,113,113,0.35)",
    })));

    const start = bars.length ? toUnixSeconds(bars[0].time) : 0;
    const visible = technicals.filter((p) => toUnixSeconds(p.time) >= start);
    const line = (key: keyof TechnicalPoint, color: string, style = 0) => {
      const s = chart.addSeries(LineSeries, { color, lineWidth: 1, lineStyle: style, priceLineVisible: false, lastValueVisible: false });
      s.setData(visible.filter((p) => p[key] != null).map((p) => ({ time: toUnixSeconds(p.time) as UTCTimestamp, value: p[key] as number })));
    };
    for (const o of overlays) {
      if (o === "bollinger") {
        line("bb_upper", "#94a3b8", 2);
        line("bb_lower", "#94a3b8", 2);
      } else {
        line(o, OVERLAY_COLORS[o]);
      }
    }
  }, [bars, technicals, overlays.join(","), height]);
  return <div ref={ref} className="w-full" style={{ height }} />;
}

export function AreaChart({ bars, height = 260 }: { bars: Bar[]; height?: number }) {
  const ref = useChart(height, (chart) => {
    const s = chart.addSeries(AreaSeries, {
      lineColor: UP, topColor: "rgba(52,211,153,0.28)", bottomColor: "rgba(52,211,153,0)", lineWidth: 2,
    });
    s.setData(bars.map((b) => ({ time: toUnixSeconds(b.time) as UTCTimestamp, value: b.close })));
  }, [bars, height]);
  return <div ref={ref} className="w-full" style={{ height }} />;
}
