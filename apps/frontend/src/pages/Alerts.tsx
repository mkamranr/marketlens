import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { InstrumentPicker } from "../components/InstrumentPicker";
import { Tag } from "../components/research";
import { Card, ErrorState, Loading } from "../components/ui";
import { formatUtc } from "../lib/format";
import { monitoring, type AlertKind, type Instrument } from "../services/api";

const KINDS: { value: AlertKind; label: string; help: string }[] = [
  { value: "price_above", label: "Price closes at or above", help: "Checked against the latest daily close every 15 minutes. Fires once, re-arms when the price falls back." },
  { value: "price_below", label: "Price closes at or below", help: "Checked against the latest daily close every 15 minutes. Fires once, re-arms when the price recovers." },
  { value: "outlook_change", label: "Research outlook changes", help: "When a new research report's outlook label differs from the previous report for any horizon." },
  { value: "material_news", label: "High-materiality news", help: "When a new research report cites news the news agent rated high materiality." },
  { value: "data_stale", label: "Market data becomes stale", help: "When the instrument's data source stops updating." },
];

const btn = "rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-700 disabled:opacity-50";

function NewAlert() {
  const qc = useQueryClient();
  const [inst, setInst] = useState<Instrument | null>(null);
  const [kind, setKind] = useState<AlertKind>("price_above");
  const [threshold, setThreshold] = useState("");
  const isPrice = kind === "price_above" || kind === "price_below";
  const create = useMutation({
    mutationFn: () => monitoring.createAlert(inst!.id, kind, isPrice ? { threshold: Number(threshold) } : {}),
    onSuccess: () => { setThreshold(""); qc.invalidateQueries({ queryKey: ["alerts"] }); },
  });
  const valid = inst && (!isPrice || Number(threshold) > 0);
  return (
    <Card title="New alert">
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); if (valid) create.mutate(); }}>
        <div>
          <span className="mb-1 block text-xs text-ink-400">Instrument</span>
          {inst ? (
            <span className="flex items-center gap-2 rounded-lg border border-ink-700 px-3 py-1.5 text-sm">
              <strong>{inst.symbol}</strong> {inst.name}
              <button type="button" className="text-xs text-accent-soft hover:underline" onClick={() => setInst(null)}>change</button>
            </span>
          ) : <InstrumentPicker onPick={setInst} placeholder="Search instrument…" />}
        </div>
        <label className="text-sm">
          <span className="mb-1 block text-xs text-ink-400">When</span>
          <select value={kind} onChange={(e) => setKind(e.target.value as AlertKind)}
            className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm">
            {KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </label>
        {isPrice && (
          <label className="text-sm">
            <span className="mb-1 block text-xs text-ink-400">Threshold {inst ? `(${inst.currency})` : ""}</span>
            <input type="number" min="0" step="any" value={threshold} onChange={(e) => setThreshold(e.target.value)}
              className="w-32 rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm" />
          </label>
        )}
        <button className="rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50" disabled={!valid || create.isPending}>Create alert</button>
      </form>
      <p className="mt-2 text-xs text-ink-400">{KINDS.find((k) => k.value === kind)!.help}</p>
      {create.error && <p role="alert" className="mt-2 text-sm text-down">{(create.error as Error).message}</p>}
    </Card>
  );
}

function Rules() {
  const qc = useQueryClient();
  const rules = useQuery({ queryKey: ["alerts"], queryFn: () => monitoring.alerts() });
  const refresh = () => qc.invalidateQueries({ queryKey: ["alerts"] });
  const toggle = useMutation({ mutationFn: ({ id, active }: { id: string; active: boolean }) => monitoring.updateAlert(id, { active }), onSuccess: refresh });
  const del = useMutation({ mutationFn: monitoring.deleteAlert, onSuccess: refresh });
  return (
    <Card title="Your alerts">
      {rules.isLoading ? <Loading /> : rules.error ? <ErrorState error={rules.error} /> : rules.data!.length === 0 ? (
        <p className="text-sm text-ink-400">No alerts yet.</p>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-ink-400">
            <tr><th className="pb-2 font-medium">Condition</th><th className="pb-2 font-medium">State</th><th className="pb-2 font-medium">Last triggered</th><th className="pb-2" /></tr>
          </thead>
          <tbody>
            {rules.data!.map((r) => (
              <tr key={r.id} className="border-t border-ink-700">
                <td className="py-2"><Link to={`/instruments/${r.instrument.id}`} className="hover:underline">{r.condition}</Link></td>
                <td className="py-2">
                  {!r.active ? <Tag>Paused</Tag> : r.armed ? <Tag tone="up">Watching</Tag> : <Tag tone="warn">Triggered — waiting to re-arm</Tag>}
                </td>
                <td className="py-2 text-xs text-ink-400">{r.last_triggered_at ? formatUtc(r.last_triggered_at) : "Never"}</td>
                <td className="py-2 text-right">
                  <span className="flex justify-end gap-2">
                    <button className={btn} onClick={() => toggle.mutate({ id: r.id, active: !r.active })}>{r.active ? "Pause" : "Resume"}</button>
                    <button className="rounded p-1 text-ink-400 hover:bg-ink-700 hover:text-white" aria-label={`Delete alert: ${r.condition}`}
                      onClick={() => del.mutate(r.id)}><Trash2 size={16} /></button>
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function History() {
  const qc = useQueryClient();
  const notes = useQuery({ queryKey: ["notifications"], queryFn: () => monitoring.notifications() });
  const readAll = useMutation({ mutationFn: monitoring.markAllRead, onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }) });
  return (
    <Card title="Notification history" actions={!!notes.data?.unread && <button className={btn} onClick={() => readAll.mutate()}>Mark all read</button>}>
      {notes.isLoading ? <Loading /> : notes.data?.items.length ? (
        <ul className="space-y-2 text-sm">
          {notes.data.items.map((n) => (
            <li key={n.id} className="border-t border-ink-700 pt-2">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="font-medium">{!n.read_at && <span className="mr-1 text-accent-soft">●<span className="sr-only">Unread</span></span>}
                  {n.link ? <Link to={n.link} className="hover:underline">{n.title}</Link> : n.title}</span>
                <span className="text-xs text-ink-400">{formatUtc(n.created_at)}</span>
              </div>
              <p className="text-ink-300">{n.body}</p>
              <p className="text-xs text-ink-400">Trigger: {n.trigger_condition}</p>
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-ink-400">No notifications yet.</p>}
    </Card>
  );
}

export function Alerts() {
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Alerts</h1>
        <p className="text-sm text-ink-400">In-app notifications for price thresholds, research outlook changes, material news and stale data.</p>
      </div>
      <NewAlert />
      <Rules />
      <History />
    </div>
  );
}
