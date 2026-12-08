import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlugZap, RefreshCw } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { SchedulesPanel, UsagePanel, UsersPanel } from "../components/AdminPanels";
import { MarketDataSettings } from "../components/DataProviders";
import { Tag } from "../components/research";
import { Card, ErrorState, Loading } from "../components/ui";
import { formatUtc } from "../lib/format";
import { admin, type AgentConfig, type LLMProvider } from "../services/api";

const input = "w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-2 text-sm";
const btn = "rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-700 disabled:opacity-50";
const primary = "rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50";

function ProviderForm({ existing, onDone }: { existing?: LLMProvider; onDone: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    id: existing?.id ?? "", name: existing?.name ?? "", provider_type: existing?.provider_type ?? "openai_compatible",
    base_url: existing?.base_url ?? "", api_key: "", enabled: existing?.enabled ?? true,
    timeout_s: String(existing?.configuration.timeout_s ?? 120),
    thinking: existing?.configuration.thinking ?? "default",
    max_concurrent: String(existing?.configuration.max_concurrent ?? 0),
  });
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        name: form.name || form.id, base_url: form.base_url || null, enabled: form.enabled,
        configuration: { timeout_s: Number(form.timeout_s) || 120, thinking: form.thinking,
          max_concurrent: Number(form.max_concurrent) || 0 },
      };
      if (form.api_key) body.api_key = form.api_key;
      return existing ? admin.updateProvider(existing.id, body)
        : admin.createProvider({ ...body, id: form.id, provider_type: form.provider_type });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["admin"] }); onDone(); },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm({ ...form, [k]: e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value });

  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }} className="grid gap-3 rounded-xl border border-ink-600 p-4 md:grid-cols-2">
      {!existing && (
        <>
          <label className="text-sm"><span className="mb-1 block text-ink-300">ID (lowercase, e.g. my-vllm)</span>
            <input required pattern="[a-z0-9][a-z0-9_-]{1,62}" value={form.id} onChange={set("id")} className={input} /></label>
          <label className="text-sm"><span className="mb-1 block text-ink-300">Type</span>
            <select value={form.provider_type} onChange={set("provider_type")} className={input}>
              <option value="openai_compatible">OpenAI-compatible (vLLM, OpenRouter, LM Studio…)</option>
              <option value="ollama">Ollama</option>
            </select></label>
        </>
      )}
      <label className="text-sm"><span className="mb-1 block text-ink-300">Display name</span>
        <input value={form.name} onChange={set("name")} className={input} /></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">Base URL</span>
        <input required={!existing || existing.provider_type !== "mock"} type="url" placeholder={form.provider_type === "ollama" ? "http://server:11434" : "http://server:8000/v1"}
          value={form.base_url} onChange={set("base_url")} className={input} /></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">API key {existing?.has_api_key && "(stored — leave empty to keep)"}</span>
        <input type="password" autoComplete="off" value={form.api_key} onChange={set("api_key")} className={input}
          placeholder="optional" /></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">Timeout (seconds)</span>
        <input type="number" min={1} max={600} value={form.timeout_s} onChange={set("timeout_s")} className={input} /></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">Thinking (reasoning models)</span>
        <select value={form.thinking} onChange={set("thinking")} className={input}>
          <option value="default">Model default</option>
          <option value="off">Off: faster answers</option>
          <option value="on">On: slower, more deliberate</option>
        </select>
        <span className="mt-1 block text-xs text-ink-400">
          {form.provider_type === "ollama" ? "Sent as Ollama's think option." : "Sent as chat_template_kwargs.enable_thinking (vLLM/SGLang, e.g. Qwen3)."}
        </span></label>
      <label className="text-sm"><span className="mb-1 block text-ink-300">Max simultaneous requests</span>
        <input type="number" min={0} max={32} value={form.max_concurrent} onChange={set("max_concurrent")} className={input} />
        <span className="mt-1 block text-xs text-ink-400">0 = unlimited. Use 1–2 for a single-GPU server; agents queue instead of timing out.</span></label>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.enabled} onChange={set("enabled")} /> Enabled</label>
      <div className="flex items-center gap-2 md:col-span-2">
        <button className={primary} disabled={save.isPending}>{existing ? "Save" : "Add provider"}</button>
        <button type="button" className={btn} onClick={onDone}>Cancel</button>
        {save.error && <span role="alert" className="text-sm text-down">{(save.error as Error).message}</span>}
      </div>
    </form>
  );
}

function ProviderRow({ p }: { p: LLMProvider }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const test = useMutation({ mutationFn: () => admin.testProvider(p.id), onSettled: () => qc.invalidateQueries({ queryKey: ["admin"] }) });
  const toggle = useMutation({ mutationFn: () => admin.updateProvider(p.id, { enabled: !p.enabled }), onSuccess: () => qc.invalidateQueries({ queryKey: ["admin"] }) });
  return (
    <li className="border-t border-ink-700 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium">{p.name} <span className="text-xs text-ink-400">({p.id} · {p.provider_type})</span></p>
          <p className="text-xs text-ink-400">
            {p.base_url ?? "no URL"} · key: {p.has_api_key ? (p.api_key_source === "env" ? `from ${p.credential_reference}` : "stored encrypted") : "none"}
            {" "}· {p.models.length} model(s)
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Tag tone={p.enabled ? "up" : "neutral"}>{p.enabled ? "enabled" : "disabled"}</Tag>
          <button className={btn} onClick={() => test.mutate()} disabled={test.isPending}>
            <span className="flex items-center gap-1"><PlugZap size={14} aria-hidden /> {test.isPending ? "Testing…" : "Test"}</span>
          </button>
          <button className={btn} onClick={() => toggle.mutate()}>{p.enabled ? "Disable" : "Enable"}</button>
          {p.provider_type !== "mock" && <button className={btn} onClick={() => setEditing(!editing)}>Edit</button>}
        </div>
      </div>
      {test.data && (
        <p className={`mt-2 text-xs ${test.data.ok ? "text-up" : "text-down"}`}>
          {test.data.ok ? `Connected in ${test.data.latency_ms} ms — models: ${test.data.models.join(", ") || "none reported"}` : `Failed: ${test.data.error}`}
        </p>
      )}
      {editing && <div className="mt-3"><ProviderForm existing={p} onDone={() => setEditing(false)} /></div>}
    </li>
  );
}

function AgentRow({ a, providers }: { a: AgentConfig; providers: LLMProvider[] }) {
  const qc = useQueryClient();
  const update = useMutation({ mutationFn: (body: Partial<AgentConfig>) => admin.updateAgent(a.name, body), onSuccess: () => qc.invalidateQueries({ queryKey: ["admin"] }) });
  const provider = providers.find((p) => p.id === a.provider);
  const problem = a.enabled && (!provider ? "provider not found" : !provider.enabled ? "provider is disabled" : null);
  return (
    <tr className="border-t border-ink-700">
      <td className="py-2 pr-3"><p className="font-medium">{a.label}</p><p className="text-xs text-ink-400">task: {a.task}</p>
        {problem && <p role="alert" className="text-xs text-down">⚠ Will fail: {problem}. Choose an enabled provider.</p>}</td>
      <td className="pr-3">
        <select aria-label={`${a.label} provider`} className={input} value={a.provider ?? ""}
          onChange={(e) => {
            const p = providers.find((x) => x.id === e.target.value);
            update.mutate({ provider: e.target.value, model: p?.models[0]?.model_name ?? "" });
          }}>
          {providers.map((p) => <option key={p.id} value={p.id} disabled={!p.enabled}>{p.name}{p.enabled ? "" : " (disabled)"}</option>)}
        </select>
      </td>
      <td className="pr-3">
        <select aria-label={`${a.label} model`} className={input} value={a.model ?? ""} onChange={(e) => update.mutate({ model: e.target.value })}>
          {!provider?.models.some((m) => m.model_name === a.model) && <option value={a.model ?? ""}>{a.model || "— select —"}</option>}
          {provider?.models.map((m) => <option key={m.id} value={m.model_name}>{m.model_name}</option>)}
        </select>
      </td>
      <td><label className="flex items-center gap-1.5 text-sm"><input type="checkbox" checked={a.enabled} onChange={(e) => update.mutate({ enabled: e.target.checked })} /> on</label></td>
      {update.error && <td role="alert" className="text-xs text-down">{(update.error as Error).message}</td>}
    </tr>
  );
}

function ReferenceData() {
  const qc = useQueryClient();
  const current = useQuery({ queryKey: ["admin", "reference"], queryFn: admin.referenceData });
  const [value, setValue] = useState<string | null>(null);
  const save = useMutation({ mutationFn: (v: string | null) => admin.setReferenceData(v),
    onSuccess: () => { setValue(null); qc.invalidateQueries({ queryKey: ["admin", "reference"] }); } });
  const shown = value ?? current.data?.sec_user_agent ?? "";
  return (
    <Card title="Reference data · SEC EDGAR">
      <p className="mb-3 text-sm text-ink-300">
        Company fundamentals come from SEC filings (free, no key). SEC requires automated clients to identify themselves
        with a name and contact email in the User-Agent; requests without one are refused. US-listed companies only.
      </p>
      {current.isLoading ? <Loading /> : current.error ? <ErrorState error={current.error} /> : (
        <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(shown.trim() || null); }}>
          <label className="min-w-72 flex-1 text-sm"><span className="mb-1 block text-ink-300">SEC contact (User-Agent)</span>
            <input value={shown} onChange={(e) => setValue(e.target.value)} placeholder="Your Company Name you@yourcompany.example"
              className={input} maxLength={200} /></label>
          <button className={primary} disabled={save.isPending || value === null}>Save</button>
          <span className="text-xs text-ink-400">
            {current.data?.sec_user_agent_source === "settings" ? "Set in Settings" :
              current.data?.sec_user_agent_source === "env" ? "Using SEC_USER_AGENT from the environment" : "Not set: fundamentals unavailable"}
          </span>
          {save.error && <span role="alert" className="w-full text-sm text-down">{(save.error as Error).message}</span>}
        </form>
      )}
    </Card>
  );
}

function NewsSources() {
  const qc = useQueryClient();
  const sources = useQuery({ queryKey: ["admin", "news"], queryFn: admin.newsSources });
  const sync = useMutation({ mutationFn: admin.syncNews, onSettled: () => qc.invalidateQueries({ queryKey: ["admin"] }) });
  return (
    <Card title="News sources" actions={
      <button className={btn} onClick={() => sync.mutate()} disabled={sync.isPending}>
        <span className="flex items-center gap-1"><RefreshCw size={14} aria-hidden className={sync.isPending ? "animate-spin" : ""} /> Sync now</span>
      </button>}>
      {sources.isLoading ? <Loading /> : sources.error ? <ErrorState error={sources.error} /> : (
        <ul className="space-y-3 text-sm">
          {sources.data!.map((s) => (
            <li key={s.id} className="border-t border-ink-700 pt-3">
              <div className="flex items-center justify-between gap-2">
                <p className="font-medium">{s.id} <span className="text-xs text-ink-400">({s.type} · tier {s.trust_tier})</span></p>
                <Tag tone={s.enabled ? "up" : "neutral"}>{s.enabled ? "enabled" : "disabled in config/news.yaml"}</Tag>
              </div>
              {s.url && <p className="text-xs text-ink-400">{s.url}</p>}
              {s.directory && <p className="text-xs text-ink-400">Folder: {s.directory}</p>}
              {s.last && (
                <p className={`text-xs ${s.last.status === "ok" ? "text-ink-300" : "text-down"}`}>
                  Last sync {formatUtc(s.last.last_sync)}: {s.last.status}, {s.last.added} new{s.last.error && ` — ${s.last.error}`}
                </p>
              )}
              {s.bundles && s.bundles.length > 0 && (
                <ul className="mt-1 space-y-0.5 text-xs">
                  {s.bundles.map((b) => (
                    <li key={b.name} className={b.status === "error" ? "text-down" : "text-ink-300"}>
                      {b.name}: {b.status}{b.articles_added != null && ` (${b.articles_added} articles)`}{b.detail && ` — ${b.detail}`}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const TABS = [
  { value: "data", label: "Data sources" },
  { value: "llm", label: "LLM & agents" },
  { value: "users", label: "Users" },
  { value: "schedules", label: "Schedules" },
  { value: "usage", label: "Usage & cost" },
  { value: "system", label: "System & audit" },
] as const;
type Tab = (typeof TABS)[number]["value"];

function LlmSettings() {
  const [adding, setAdding] = useState(false);
  const providers = useQuery({ queryKey: ["admin", "providers"], queryFn: admin.providers });
  const agents = useQuery({ queryKey: ["admin", "agents"], queryFn: admin.agents });
  if (providers.isLoading) return <Loading />;
  if (providers.error) return <ErrorState error={providers.error} />;
  return (
    <div className="space-y-6">
      <Card title="LLM providers" actions={!adding && <button className={primary} onClick={() => setAdding(true)}>Add provider</button>}>
        {adding && <div className="mb-4"><ProviderForm onDone={() => setAdding(false)} /></div>}
        <p className="mb-2 text-xs text-ink-400">
          Add your server's LLM, press <strong>Test</strong> to discover its models, then assign a model to each agent below.
          API keys are encrypted at rest and never shown again.
        </p>
        <ul>{providers.data!.map((p) => <ProviderRow key={p.id} p={p} />)}</ul>
      </Card>

      <Card title="Agents">
        {agents.isLoading ? <Loading /> : agents.error ? <ErrorState error={agents.error} /> : (
          <>
          {(() => {
            const broken = agents.data!.filter((a) => a.enabled && !providers.data!.some((p) => p.id === a.provider && p.enabled));
            return broken.length > 0 && (
              <p role="alert" className="mb-3 rounded-lg border border-down/40 bg-down/10 p-3 text-sm text-down">
                {broken.length} agent(s) are routed to a missing or disabled provider and will fail in research runs:
                {" "}{broken.map((a) => a.label).join(", ")}.
              </p>
            );
          })()}
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs uppercase tracking-wide text-ink-400">
              <th className="pb-2 font-medium">Agent</th><th className="pb-2 font-medium">Provider</th>
              <th className="pb-2 font-medium">Model</th><th className="pb-2 font-medium">Enabled</th></tr></thead>
            <tbody>{agents.data!.map((a) => <AgentRow key={a.name} a={a} providers={providers.data!} />)}</tbody>
          </table>
          </>
        )}
      </Card>
    </div>
  );
}

function SystemSettings() {
  const health = useQuery({ queryKey: ["admin", "health"], queryFn: admin.health });
  const audit = useQuery({ queryKey: ["admin", "audit"], queryFn: admin.auditLogs });
  return (
    <div className="space-y-6">
      <Card title="Recent agent failures">
        {health.data?.recent_agent_failures.length ? (
          <ul className="space-y-2 text-sm">
            {health.data.recent_agent_failures.map((f, i) => (
              <li key={i} className="border-t border-ink-700 pt-2">
                <Link to={`/research/${f.research_run_id}`} className="font-medium hover:underline">{f.agent}</Link>
                <span className="text-xs text-ink-400"> · {formatUtc(f.at)}</span>
                <p className="text-xs text-down">{f.error}</p>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-ink-400">No failures recorded.</p>}
      </Card>

      <Card title="Audit log">
        {audit.data && (
          <ul className="max-h-80 space-y-1 overflow-auto text-xs">
            {audit.data.map((e) => (
              <li key={e.id} className="flex gap-3 border-t border-ink-700 py-1">
                <span className="w-40 shrink-0 text-ink-400">{formatUtc(e.at)}</span>
                <span className="w-24 shrink-0">{e.actor}</span>
                <span>{e.action} {e.resource_type}{e.resource_id && ` ${e.resource_id}`}</span>
                <span className="truncate text-ink-400">{JSON.stringify(e.metadata)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

export function Settings() {
  const [params, setParams] = useSearchParams();
  const tab = (TABS.some((t) => t.value === params.get("tab")) ? params.get("tab") : "data") as Tab;
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Settings</h1>
        <p className="text-sm text-ink-400">Administration: data sources, LLMs, users, scheduled jobs, usage and audit history. Changes are audit-logged.</p>
      </div>
      <nav aria-label="Settings sections" className="flex flex-wrap gap-1 border-b border-ink-700">
        {TABS.map((t) => (
          <button key={t.value} type="button" aria-current={t.value === tab ? "page" : undefined}
            onClick={() => setParams({ tab: t.value })}
            className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium ${t.value === tab ? "border-accent text-white" : "border-transparent text-ink-400 hover:text-white"}`}>
            {t.label}
          </button>
        ))}
      </nav>
      {tab === "data" && <div className="space-y-6"><MarketDataSettings /><ReferenceData /><NewsSources /></div>}
      {tab === "llm" && <LlmSettings />}
      {tab === "users" && <UsersPanel />}
      {tab === "schedules" && <SchedulesPanel />}
      {tab === "usage" && <UsagePanel />}
      {tab === "system" && <SystemSettings />}
    </div>
  );
}
