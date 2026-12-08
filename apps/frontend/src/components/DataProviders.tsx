import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlugZap, RefreshCw } from "lucide-react";
import { useState } from "react";
import { formatUtc } from "../lib/format";
import { admin, type BudgetWindow, type DataProviderConfig } from "../services/api";
import { Tag } from "./research";
import { Card, ErrorState, Loading } from "./ui";

const input = "w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-2 text-sm";
const btn = "rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-700 disabled:opacity-50";
const primary = "rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50";
const WINDOWS: [BudgetWindow, string][] = [["per_minute", "per minute"], ["per_day", "per day"], ["per_month", "per month"]];
const ASSET_LABELS: Record<string, string> = {
  equity: "Stocks", etf: "ETFs", index: "Indices", crypto: "Crypto", forex: "Forex", commodity: "Commodities",
};

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["admin"] });
}

function EditForm({ p, onDone }: { p: DataProviderConfig; onDone: () => void }) {
  const invalidate = useInvalidate();
  const limits = p.settings.limits ?? {};
  const [form, setForm] = useState({
    api_key: "", base_url: p.settings.base_url ?? "", channel: p.settings.channel ?? "",
    history_days: p.settings.history_days ? String(p.settings.history_days) : "",
    per_minute: String(limits.per_minute ?? ""), per_day: String(limits.per_day ?? ""), per_month: String(limits.per_month ?? ""),
  });
  const save = useMutation({
    mutationFn: () => {
      const settings: Record<string, unknown> = {
        base_url: form.base_url,
        limits: Object.fromEntries(WINDOWS.map(([w]) => [w, form[w] ? Number(form[w]) : null])),
      };
      if (form.channel) settings.channel = form.channel;
      if (form.history_days) settings.history_days = Number(form.history_days);
      const body: Record<string, unknown> = { settings };
      if (form.api_key.trim()) body.api_key = form.api_key.trim();
      return admin.updateDataProvider(p.id, body);
    },
    onSuccess: () => { invalidate(); onDone(); },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }} className="mt-3 grid gap-3 rounded-xl border border-ink-600 p-4 md:grid-cols-2">
      <label className="text-sm md:col-span-2"><span className="mb-1 block text-ink-300">
        API key {p.has_api_key && "(configured — leave empty to keep)"}</span>
        <input type="password" autoComplete="off" value={form.api_key} onChange={set("api_key")} className={input}
          placeholder={p.has_api_key ? "••••••••" : "paste the key"} /></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">Base URL</span>
        <input type="url" required value={form.base_url} onChange={set("base_url")} className={input} /></label>
      {p.provider_type === "pyth" ? (
        <label className="text-sm"><span className="mb-1 block text-ink-300">Channel</span>
          <input value={form.channel} onChange={set("channel")} className={input} placeholder="fixed_rate@200ms" /></label>
      ) : (
        <label className="text-sm"><span className="mb-1 block text-ink-300">History depth (days, plan limit)</span>
          <input type="number" min={1} value={form.history_days} onChange={set("history_days")} className={input} placeholder="unlimited" /></label>
      )}
      <fieldset className="grid grid-cols-3 gap-2 md:col-span-2">
        <legend className="mb-1 text-sm text-ink-300">Request budget (leave empty for none)</legend>
        {WINDOWS.map(([w, label]) => (
          <label key={w} className="text-xs"><span className="mb-1 block text-ink-400">{label}</span>
            <input type="number" min={0} value={form[w]} onChange={set(w)} className={input} /></label>
        ))}
      </fieldset>
      <div className="flex items-center gap-2 md:col-span-2">
        <button className={primary} disabled={save.isPending}>Save</button>
        <button type="button" className={btn} onClick={onDone}>Cancel</button>
        {save.error && <span role="alert" className="text-sm text-down">{(save.error as Error).message}</span>}
      </div>
    </form>
  );
}

function usageText(p: DataProviderConfig): string | null {
  if (!p.usage) return null;
  const limits = p.settings.limits ?? {};
  const parts = WINDOWS.filter(([w]) => limits[w]).map(([w, label]) => `${p.usage![w]}/${limits[w]} ${label}`);
  return parts.length ? `Used: ${parts.join(" · ")}` : `Calls today: ${p.usage.per_day}`;
}

function ProviderItem({ p }: { p: DataProviderConfig }) {
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState(false);
  const test = useMutation({ mutationFn: () => admin.testDataProvider(p.id), onSettled: invalidate });
  const toggle = useMutation({ mutationFn: () => admin.updateDataProvider(p.id, { enabled: !p.enabled }), onSuccess: invalidate });
  const clearKey = useMutation({ mutationFn: () => admin.updateDataProvider(p.id, { clear_api_key: true }), onSuccess: invalidate });
  const budgeted = !!(p.settings.limits?.per_day || p.settings.limits?.per_month);
  const status = !p.enabled ? "disabled" : p.requires_api_key && !p.has_api_key ? "needs key" : "active";

  return (
    <li className="border-t border-ink-700 py-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium">{p.id} <span className="text-xs text-ink-400">({p.provider_type})</span></p>
          <p className="text-xs text-ink-400">{p.description}</p>
          {p.requires_api_key && (
            <p className="text-xs text-ink-400">
              Key: {p.has_api_key ? (p.api_key_source === "env" ? `from environment ${p.credential_reference}` : "stored encrypted") : `none (enter one, or set ${p.credential_reference})`}
              {usageText(p) && <> · {usageText(p)}</>}
            </p>
          )}
          {p.last_error && <p className="text-xs text-down">Last error: {p.last_error}</p>}
          {!p.last_error && p.last_success_at && <p className="text-xs text-ink-400">Last success {formatUtc(p.last_success_at)}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Tag tone={status === "active" ? "up" : status === "needs key" ? "down" : "neutral"}>{status}</Tag>
          {p.requires_api_key && (
            <>
              <button className={btn} disabled={test.isPending || !p.has_api_key}
                title={budgeted ? "Uses one request from this provider's budget" : undefined}
                onClick={() => (!budgeted || confirm(`Testing ${p.id} uses one request from its limited budget. Continue?`)) && test.mutate()}>
                <span className="flex items-center gap-1"><PlugZap size={14} aria-hidden /> {test.isPending ? "Testing…" : "Test"}</span>
              </button>
              <button className={btn} onClick={() => toggle.mutate()}>{p.enabled ? "Disable" : "Enable"}</button>
              <button className={btn} onClick={() => setEditing(!editing)}>Configure</button>
              {p.api_key_source === "encrypted" && (
                <button className={btn} onClick={() => confirm(`Remove the stored ${p.id} API key?`) && clearKey.mutate()}>Remove key</button>
              )}
            </>
          )}
        </div>
      </div>
      {test.data && <p className={`mt-2 text-xs ${test.data.ok ? "text-up" : "text-down"}`}>{test.data.detail}</p>}
      {toggle.error && <p role="alert" className="mt-2 text-xs text-down">{(toggle.error as Error).message}</p>}
      {editing && <EditForm p={p} onDone={() => setEditing(false)} />}
    </li>
  );
}

function RoutingTable({ providers }: { providers: DataProviderConfig[] }) {
  const invalidate = useInvalidate();
  const routing = useQuery({ queryKey: ["admin", "data-routing"], queryFn: admin.dataRouting });
  const update = useMutation({ mutationFn: admin.updateDataRouting, onSuccess: invalidate });
  if (routing.isLoading) return <Loading />;
  if (routing.error) return <ErrorState error={routing.error} />;
  const { routing: r, serving, available } = routing.data!;
  const usable = (id: string) => providers.find((p) => p.id === id && p.enabled && p.has_api_key);
  const choose = (ac: string, slot: 0 | 1, value: string) => {
    const next = [...(r[ac] ?? [])];
    next[slot] = value;
    update.mutate({ [ac]: [...new Set(next.filter(Boolean))] });
  };
  const servingBy = Object.entries(serving).reduce<Record<string, string[]>>((acc, [sym, chain]) => {
    (acc[chain[0]] ??= []).push(sym);
    return acc;
  }, {});

  return (
    <>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs uppercase tracking-wide text-ink-400">
          <th className="pb-2 font-medium">Asset class</th><th className="pb-2 font-medium">Primary</th>
          <th className="pb-2 font-medium">Fallback (on provider errors)</th></tr></thead>
        <tbody>
          {Object.keys(r).map((ac) => (
            <tr key={ac} className="border-t border-ink-700">
              <td className="py-2 pr-3 font-medium">{ASSET_LABELS[ac] ?? ac}</td>
              {([0, 1] as const).map((slot) => (
                <td key={slot} className="pr-3">
                  <select aria-label={`${ac} ${slot ? "fallback" : "primary"} provider`} className={input}
                    value={r[ac]?.[slot] ?? ""} disabled={slot === 1 && !r[ac]?.[0]}
                    onChange={(e) => choose(ac, slot, e.target.value)}>
                    <option value="">{slot ? "none" : "demo data (mock)"}</option>
                    {available.map((id) => <option key={id} value={id}>{id}{usable(id) ? "" : " (inactive)"}</option>)}
                  </select>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {update.error && <p role="alert" className="mt-2 text-xs text-down">{(update.error as Error).message}</p>}
      <div className="mt-4 space-y-1 text-xs">
        <p className="text-ink-300">Currently serving (an inactive or unsupported provider is skipped; with none left, demo data is used):</p>
        {Object.entries(servingBy).map(([pid, syms]) => (
          <p key={pid}><span className={pid === "mock" ? "text-warn" : "text-up"}>{pid === "mock" ? "mock (DEMO)" : pid}</span>: {syms.join(", ")}</p>
        ))}
      </div>
    </>
  );
}

export function MarketDataSettings() {
  const invalidate = useInvalidate();
  const providers = useQuery({ queryKey: ["admin", "data-providers"], queryFn: admin.dataProviders });
  const sync = useMutation({ mutationFn: admin.syncMarketData, onSettled: invalidate });
  return (
    <>
      <Card title="Market data providers" actions={
        <button className={btn} onClick={() => sync.mutate()} disabled={sync.isPending}>
          <span className="flex items-center gap-1"><RefreshCw size={14} aria-hidden className={sync.isPending ? "animate-spin" : ""} /> Sync now</span>
        </button>}>
        <p className="mb-2 text-xs text-ink-400">
          Enter each provider's API key, enable it and press <strong>Test</strong>. Keys are encrypted at rest and never shown again.
          Budgets stop requests before a plan limit is hit. Switching an instrument between demo and real data replaces its
          stored history (the two are never mixed).
          {sync.isSuccess && " Sync queued: new sessions are fetched in the background within the request budgets."}
        </p>
        {providers.isLoading ? <Loading /> : providers.error ? <ErrorState error={providers.error} /> : (
          <ul>{providers.data!.map((p) => <ProviderItem key={p.id} p={p} />)}</ul>
        )}
      </Card>
      <Card title="Market data routing">
        {providers.data && <RoutingTable providers={providers.data} />}
      </Card>
    </>
  );
}
