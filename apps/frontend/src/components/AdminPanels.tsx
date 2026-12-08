import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { useState } from "react";
import { formatNumber, formatUtc } from "../lib/format";
import { admin, type ModelPrice, type Role, type Schedule, type User } from "../services/api";
import { useAuth } from "./Auth";
import { Tag } from "./research";
import { Card, ErrorState, Loading, Segmented } from "./ui";

const input = "rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm";
const btn = "rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-700 disabled:opacity-50";
const primary = "rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50";
const ROLES: { value: Role; text: string }[] = [
  { value: "readonly", text: "Read-only — view markets, research and reports" },
  { value: "standard", text: "Standard — plus watchlists and alerts" },
  { value: "analyst", text: "Analyst — plus run research and forecasts" },
  { value: "admin", text: "Admin — plus settings and user management" },
];

// ---------------------------------------------------------------- users

function NewUser({ onDone }: { onDone: () => void }) {
  const [form, setForm] = useState({ email: "", name: "", role: "standard" as Role, password: "" });
  const create = useMutation({ mutationFn: () => admin.createUser(form), onSuccess: onDone });
  return (
    <form className="mb-4 grid gap-2 rounded-xl border border-ink-700 p-3 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <input className={input} type="email" placeholder="Email" aria-label="Email" required value={form.email}
        onChange={(e) => setForm({ ...form, email: e.target.value })} />
      <input className={input} placeholder="Name" aria-label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <select className={input} aria-label="Role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
        {ROLES.map((r) => <option key={r.value} value={r.value}>{r.text}</option>)}
      </select>
      <input className={input} type="password" autoComplete="new-password" placeholder="Temporary password (10+ characters)"
        aria-label="Temporary password" minLength={10} required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
      <p className="text-xs text-ink-400 sm:col-span-2">The user must choose their own password at first sign-in. Share the temporary one through a separate channel.</p>
      {create.error && <p role="alert" className="text-sm text-down sm:col-span-2">{(create.error as Error).message}</p>}
      <div className="flex gap-2"><button className={primary} disabled={create.isPending}>Create user</button><button type="button" className={btn} onClick={onDone}>Cancel</button></div>
    </form>
  );
}

function UserRow({ u, self }: { u: User; self: boolean }) {
  const qc = useQueryClient();
  const [reset, setReset] = useState("");
  const update = useMutation({
    mutationFn: (body: Parameters<typeof admin.updateUser>[1]) => admin.updateUser(u.id, body),
    onSuccess: () => { setReset(""); qc.invalidateQueries({ queryKey: ["admin", "users"] }); },
  });
  return (
    <tr className="border-t border-ink-700 align-top">
      <td className="py-2">
        <span className="font-medium">{u.name}</span>{self && <span className="text-xs text-ink-400"> (you)</span>}
        <span className="block text-xs text-ink-400">{u.email}</span>
        {update.error && <span role="alert" className="block text-xs text-down">{(update.error as Error).message}</span>}
      </td>
      <td className="py-2">
        <select className={input} aria-label={`Role for ${u.email}`} value={u.role} onChange={(e) => update.mutate({ role: e.target.value as Role })}>
          {ROLES.map((r) => <option key={r.value} value={r.value}>{r.value}</option>)}
        </select>
      </td>
      <td className="py-2">{u.active ? <Tag tone="up">Active</Tag> : <Tag tone="down">Disabled</Tag>}
        {u.must_change_password && <span className="block text-[11px] text-warn">Must change password</span>}</td>
      <td className="py-2 text-xs text-ink-400">{u.last_login_at ? formatUtc(u.last_login_at) : "Never"}</td>
      <td className="py-2">
        <div className="flex flex-wrap justify-end gap-2">
          <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); update.mutate({ password: reset }); }}>
            <input className={`${input} w-40`} type="password" autoComplete="new-password" placeholder="New temp. password"
              aria-label={`Reset password for ${u.email}`} value={reset} onChange={(e) => setReset(e.target.value)} />
            <button className={btn} disabled={reset.length < 10}>Reset</button>
          </form>
          <button className={btn} onClick={() => update.mutate({ active: !u.active })}>{u.active ? "Disable" : "Enable"}</button>
        </div>
      </td>
    </tr>
  );
}

export function UsersPanel() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const users = useQuery({ queryKey: ["admin", "users"], queryFn: admin.users });
  return (
    <Card title="Users" actions={!adding && <button className={primary} onClick={() => setAdding(true)}>Add user</button>}>
      {adding && <NewUser onDone={() => { setAdding(false); qc.invalidateQueries({ queryKey: ["admin", "users"] }); }} />}
      <p className="mb-2 text-xs text-ink-400">Changing a role, disabling a user or resetting a password signs them out everywhere. The last active admin cannot be removed.</p>
      {users.isLoading ? <Loading /> : users.error ? <ErrorState error={users.error} /> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr><th className="pb-2 font-medium">User</th><th className="pb-2 font-medium">Role</th><th className="pb-2 font-medium">Status</th><th className="pb-2 font-medium">Last sign-in</th><th /></tr>
            </thead>
            <tbody>{users.data!.map((u) => <UserRow key={u.id} u={u} self={u.id === user.id} />)}</tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- schedules

function every(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440} day(s)`;
  if (minutes % 60 === 0) return `${minutes / 60} hour(s)`;
  return `${minutes} min`;
}

function ScheduleRow({ s }: { s: Schedule }) {
  const qc = useQueryClient();
  const [interval, setInterval] = useState(String(s.interval_minutes));
  const refresh = () => qc.invalidateQueries({ queryKey: ["admin", "schedules"] });
  const update = useMutation({ mutationFn: (body: Parameters<typeof admin.updateSchedule>[1]) => admin.updateSchedule(s.job, body), onSuccess: refresh });
  const run = useMutation({ mutationFn: () => admin.runSchedule(s.job), onSuccess: () => setTimeout(refresh, 1500) });
  const last = s.last_run;
  return (
    <tr className="border-t border-ink-700 align-top">
      <td className="py-2">
        <span className="font-medium">{s.job}</span>
        <span className="block text-xs text-ink-400">{s.description}</span>
        {update.error && <span role="alert" className="block text-xs text-down">{(update.error as Error).message}</span>}
      </td>
      <td className="py-2">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={s.enabled} onChange={(e) => update.mutate({ enabled: e.target.checked })} />
          {s.enabled ? `every ${every(s.interval_minutes)}` : "Off"}
        </label>
        <form className="mt-1 flex gap-1" onSubmit={(e) => { e.preventDefault(); update.mutate({ interval_minutes: Number(interval) }); }}>
          <input type="number" min={5} max={10080} className={`${input} w-24`} aria-label={`Interval for ${s.job} in minutes`}
            value={interval} onChange={(e) => setInterval(e.target.value)} />
          <button className={btn} disabled={Number(interval) === s.interval_minutes}>Set min</button>
        </form>
      </td>
      <td className="py-2 text-xs">
        {last ? (
          <>
            <Tag tone={last.status === "ok" ? "up" : last.status === "failed" ? "down" : "neutral"}>{last.status}</Tag>
            <span className="ml-1 text-ink-400">{formatUtc(last.started_at)} · {last.trigger}</span>
            <span className="block max-w-xs truncate text-ink-400" title={JSON.stringify(last.detail)}>{JSON.stringify(last.detail)}</span>
          </>
        ) : <span className="text-ink-400">Never run</span>}
      </td>
      <td className="py-2 text-xs text-ink-400">{s.running ? "Running…" : s.next_due ? formatUtc(s.next_due) : "—"}</td>
      <td className="py-2 text-right">
        <button className={btn} disabled={s.running || run.isPending} onClick={() => run.mutate()} aria-label={`Run ${s.job} now`}>
          <Play size={13} className="inline" aria-hidden /> Run now
        </button>
      </td>
    </tr>
  );
}

export function SchedulesPanel() {
  const schedules = useQuery({ queryKey: ["admin", "schedules"], queryFn: admin.schedules, refetchInterval: 15_000 });
  const runs = useQuery({ queryKey: ["admin", "schedules", "runs"], queryFn: admin.scheduleRuns, refetchInterval: 15_000 });
  return (
    <div className="space-y-6">
      <Card title="Scheduled jobs">
        <p className="mb-2 text-xs text-ink-400">Jobs run inside the backend, one at a time. The scheduler is off when the server sets SCHEDULER_ENABLED=false.</p>
        {schedules.isLoading ? <Loading /> : schedules.error ? <ErrorState error={schedules.error} /> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-400">
                <tr><th className="pb-2 font-medium">Job</th><th className="pb-2 font-medium">Schedule</th><th className="pb-2 font-medium">Last run</th><th className="pb-2 font-medium">Next due</th><th /></tr>
              </thead>
              <tbody>{schedules.data!.map((s) => <ScheduleRow key={s.job} s={s} />)}</tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="Recent job runs">
        {runs.data?.length ? (
          <ul className="max-h-80 space-y-1 overflow-auto text-xs">
            {runs.data.map((r) => (
              <li key={r.id} className="flex gap-3 border-t border-ink-700 py-1">
                <span className="w-40 shrink-0 text-ink-400">{formatUtc(r.started_at)}</span>
                <span className="w-36 shrink-0">{r.job}</span>
                <span className={`w-14 shrink-0 ${r.status === "failed" ? "text-down" : r.status === "ok" ? "text-up" : ""}`}>{r.status}</span>
                <span className="w-16 shrink-0 text-ink-400">{r.trigger}</span>
                <span className="truncate text-ink-400">{JSON.stringify(r.detail)}</span>
              </li>
            ))}
          </ul>
        ) : <p className="text-sm text-ink-400">No runs yet.</p>}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- usage & cost

const usd = (v: number | null) => (v === null ? "—" : `$${v.toFixed(v < 1 ? 4 : 2)}`);

function PriceRow({ m }: { m: ModelPrice }) {
  const qc = useQueryClient();
  const [inp, setInp] = useState(m.input_cost_per_mtok?.toString() ?? "");
  const [out, setOut] = useState(m.output_cost_per_mtok?.toString() ?? "");
  const save = useMutation({
    mutationFn: () => admin.setModelPrice(m.id, { input_cost_per_mtok: inp === "" ? null : Number(inp), output_cost_per_mtok: out === "" ? null : Number(out) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["admin"] }),
  });
  return (
    <tr className="border-t border-ink-700">
      <td className="py-2">{m.provider_id}/{m.model_name}</td>
      <td className="py-2"><input type="number" min={0} step="any" className={`${input} w-28`} aria-label={`Input price for ${m.model_name}`} value={inp} onChange={(e) => setInp(e.target.value)} placeholder="—" /></td>
      <td className="py-2"><input type="number" min={0} step="any" className={`${input} w-28`} aria-label={`Output price for ${m.model_name}`} value={out} onChange={(e) => setOut(e.target.value)} placeholder="—" /></td>
      <td className="py-2 text-right">
        <button className={btn} disabled={save.isPending} onClick={() => save.mutate()}>Save</button>
        {save.error && <span role="alert" className="block text-xs text-down">{(save.error as Error).message}</span>}
      </td>
    </tr>
  );
}

export function UsagePanel() {
  const [days, setDays] = useState<"7" | "30" | "90">("30");
  const usage = useQuery({ queryKey: ["admin", "usage", days], queryFn: () => admin.usage(Number(days)) });
  const models = useQuery({ queryKey: ["admin", "models"], queryFn: admin.models });
  const u = usage.data;
  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <p className="text-sm text-ink-400">LLM tokens are recorded per agent step; cost is estimated from the prices you enter below.</p>
        <Segmented label="Period" options={[{ value: "7", label: "7 days" }, { value: "30", label: "30 days" }, { value: "90", label: "90 days" }]} value={days} onChange={setDays} />
      </div>
      {usage.isLoading ? <Loading /> : usage.error ? <ErrorState error={usage.error} /> : u && (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <Card><p className="text-xs text-ink-400">Estimated LLM cost</p><p className="text-2xl font-semibold tabular-nums">{usd(u.llm.total_cost_usd)}</p>
              {u.llm.unpriced_models.length > 0 && <p className="text-xs text-ink-400">Unpriced: {u.llm.unpriced_models.join(", ")}</p>}</Card>
            <Card><p className="text-xs text-ink-400">LLM tokens (prompt + completion)</p>
              <p className="text-2xl font-semibold tabular-nums">{formatNumber(u.llm.models.reduce((a, m) => a + m.prompt_tokens + m.completion_tokens, 0), 0)}</p></Card>
            <Card><p className="text-xs text-ink-400">Research runs</p>
              <p className="text-2xl font-semibold tabular-nums">{u.research_runs.reduce((a, r) => a + r.total, 0)}</p></Card>
          </div>
          <Card title="LLM usage by model">
            {u.llm.models.length === 0 ? <p className="text-sm text-ink-400">No LLM calls in this period.</p> : (
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-ink-400"><tr><th className="pb-2 font-medium">Model</th><th className="pb-2 text-right font-medium">Calls</th><th className="pb-2 text-right font-medium">Prompt tokens</th><th className="pb-2 text-right font-medium">Completion tokens</th><th className="pb-2 text-right font-medium">Est. cost</th></tr></thead>
                <tbody>{u.llm.models.map((m) => (
                  <tr key={`${m.provider_id}/${m.model}`} className="border-t border-ink-700 tabular-nums">
                    <td className="py-2">{m.provider_id}/{m.model}</td><td className="py-2 text-right">{m.calls}</td>
                    <td className="py-2 text-right">{formatNumber(m.prompt_tokens, 0)}</td><td className="py-2 text-right">{formatNumber(m.completion_tokens, 0)}</td>
                    <td className="py-2 text-right">{usd(m.cost_usd)}</td>
                  </tr>))}</tbody>
              </table>
            )}
          </Card>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="Research runs by user">
              {u.research_runs.length === 0 ? <p className="text-sm text-ink-400">None in this period.</p> : (
                <table className="w-full text-sm">
                  <thead className="text-left text-xs text-ink-400"><tr><th className="pb-2 font-medium">User</th><th className="pb-2 text-right font-medium">Total</th><th className="pb-2 text-right font-medium">Completed</th><th className="pb-2 text-right font-medium">Partial</th><th className="pb-2 text-right font-medium">Failed</th></tr></thead>
                  <tbody>{u.research_runs.map((r) => (
                    <tr key={r.user} className="border-t border-ink-700 tabular-nums"><td className="py-2">{r.user}</td><td className="py-2 text-right">{r.total}</td>
                      <td className="py-2 text-right">{r.completed ?? 0}</td><td className="py-2 text-right">{r.partial ?? 0}</td><td className="py-2 text-right">{r.failed ?? 0}</td></tr>))}</tbody>
                </table>
              )}
            </Card>
            <Card title="Market-data provider calls">
              {u.provider_calls.length === 0 ? <p className="text-sm text-ink-400">No outbound provider calls in this period.</p> : (
                <table className="w-full text-sm">
                  <thead className="text-left text-xs text-ink-400"><tr><th className="pb-2 font-medium">Provider</th><th className="pb-2 text-right font-medium">Calls</th><th className="pb-2 font-medium pl-4">By status</th></tr></thead>
                  <tbody>{u.provider_calls.map((p) => (
                    <tr key={p.provider_id} className="border-t border-ink-700"><td className="py-2">{p.provider_id}</td><td className="py-2 text-right tabular-nums">{p.total}</td>
                      <td className="py-2 pl-4 text-xs text-ink-400">{Object.entries(p).filter(([k]) => k !== "provider_id" && k !== "total").map(([k, v]) => `${k}: ${v}`).join(", ")}</td></tr>))}</tbody>
                </table>
              )}
              <p className="mt-2 text-xs text-ink-400">Current per-minute/day/month budgets are shown under Market data.</p>
            </Card>
          </div>
        </>
      )}
      <Card title="Model prices (USD per million tokens)">
        <p className="mb-2 text-xs text-ink-400">Leave empty for self-hosted models; their usage is shown as tokens only.</p>
        {models.isLoading ? <Loading /> : models.data?.length ? (
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-400"><tr><th className="pb-2 font-medium">Model</th><th className="pb-2 font-medium">Input</th><th className="pb-2 font-medium">Output</th><th /></tr></thead>
            <tbody>{models.data.map((m) => <PriceRow key={m.id} m={m} />)}</tbody>
          </table>
        ) : <p className="text-sm text-ink-400">No models registered.</p>}
      </Card>
    </div>
  );
}
