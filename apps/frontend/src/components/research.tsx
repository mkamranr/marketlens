import { CircleAlert, CircleCheck, CircleDashed, CircleMinus, CircleX, LoaderCircle } from "lucide-react";
import type { RunStatus, StepStatus } from "../services/api";

const STEP_STYLE: Record<StepStatus, { icon: typeof CircleCheck; cls: string; label: string }> = {
  pending: { icon: CircleDashed, cls: "text-ink-400", label: "Pending" },
  running: { icon: LoaderCircle, cls: "text-accent-soft animate-spin", label: "Running" },
  completed: { icon: CircleCheck, cls: "text-up", label: "Completed" },
  failed: { icon: CircleX, cls: "text-down", label: "Failed" },
  skipped: { icon: CircleMinus, cls: "text-ink-400", label: "Skipped" },
};

export function StepIcon({ status }: { status: StepStatus }) {
  const { icon: Icon, cls, label } = STEP_STYLE[status];
  return <Icon size={18} className={cls} aria-label={label} />;
}

const RUN_STYLE: Record<RunStatus, string> = {
  queued: "border-ink-600 text-ink-300",
  running: "border-accent/50 text-accent-soft",
  completed: "border-up/40 text-up",
  partial: "border-warn/40 text-warn",
  failed: "border-down/40 text-down",
};

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${RUN_STYLE[status]}`}>
      {status === "partial" && <CircleAlert size={12} aria-hidden />}
      {status}
    </span>
  );
}

export function Tag({ children, tone = "neutral" }: { children: React.ReactNode; tone?: "neutral" | "up" | "down" | "warn" }) {
  const cls = { neutral: "bg-ink-700 text-ink-300", up: "bg-up/15 text-up", down: "bg-down/15 text-down", warn: "bg-warn/15 text-warn" }[tone];
  return <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${cls}`}>{children}</span>;
}

export function stanceTone(s: string): "up" | "down" | "neutral" | "warn" {
  if (s === "bullish" || s === "positive") return "up";
  if (s === "bearish" || s === "negative") return "down";
  if (s === "mixed") return "warn";
  return "neutral";
}
