import { ArrowDownRight, ArrowUpRight, Info, Minus, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { direction, formatPct } from "../lib/format";

export function Card({ title, actions, children, className = "" }: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-2xl border border-ink-700 bg-ink-800/80 p-5 ${className}`}>
      {(title || actions) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-base font-semibold text-slate-100">{title}</h2>}
          {actions}
        </header>
      )}
      {children}
    </section>
  );
}

/** Change shown with sign, arrow icon and colour — colour is never the only cue. */
export function Change({ fraction, className = "" }: { fraction: number | null | undefined; className?: string }) {
  const dir = direction(fraction);
  const Icon = dir === "up" ? ArrowUpRight : dir === "down" ? ArrowDownRight : Minus;
  const color = dir === "up" ? "text-up" : dir === "down" ? "text-down" : "text-ink-300";
  return (
    <span className={`inline-flex items-center gap-0.5 font-medium tabular-nums ${color} ${className}`}>
      <Icon aria-hidden size={14} />
      {formatPct(fraction)}
    </span>
  );
}

export function InfoTip({ label, text }: { label: string; text: string }) {
  return (
    <span className="group relative inline-flex">
      <button type="button" aria-label={`About ${label}`} className="text-ink-400 hover:text-ink-300">
        <Info size={13} aria-hidden />
      </button>
      <span role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-2 hidden w-64 -translate-x-1/2 rounded-lg border border-ink-600 bg-ink-900 p-2.5 text-xs leading-relaxed text-ink-300 shadow-xl group-focus-within:block group-hover:block">
        {text}
      </span>
    </span>
  );
}

export function FreshnessBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    demo: "border-warn/40 bg-warn/10 text-warn",
    stale: "border-down/40 bg-down/10 text-down",
    unavailable: "border-down/40 bg-down/10 text-down",
  };
  const label: Record<string, string> = { demo: "Demo data", stale: "Stale", unavailable: "Unavailable", ok: "Fresh" };
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${styles[status] ?? "border-up/40 bg-up/10 text-up"}`}>
      {label[status] ?? status}
    </span>
  );
}

export function Planned({ title, phase, children }: { title: string; phase: string; children?: ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-ink-600 p-6 text-center">
      <p className="text-sm font-semibold text-slate-200">{title}</p>
      <p className="mt-1 text-xs uppercase tracking-wide text-accent-soft">Planned — {phase}</p>
      {children && <p className="mx-auto mt-2 max-w-md text-sm text-ink-400">{children}</p>}
    </div>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return <p role="status" className="animate-pulse py-6 text-center text-sm text-ink-400">{label}</p>;
}

export function ErrorState({ error }: { error: unknown }) {
  return (
    <p role="alert" className="flex items-center justify-center gap-2 py-6 text-sm text-down">
      <TriangleAlert size={16} aria-hidden /> Could not load data: {error instanceof Error ? error.message : String(error)}
    </p>
  );
}

export function Segmented<T extends string>({ options, value, onChange, label }: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex rounded-lg bg-ink-900 p-0.5">
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} onClick={() => onChange(o.value)}
          className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${o.value === value ? "bg-accent text-white" : "text-ink-300 hover:text-white"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
