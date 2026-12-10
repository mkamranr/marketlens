import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell, BookOpen, ChartCandlestick, CircleUser, FileText, FlaskConical, LayoutDashboard, LineChart, LogOut, Search,
  Settings, Star,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { formatUtc } from "../lib/format";
import { api, monitoring, type Instrument, type Role } from "../services/api";
import { ChangePasswordForm, useAuth } from "./Auth";

const NAV: { to: string; label: string; icon: typeof Star; role: Role }[] = [
  { to: "/", label: "Overview", icon: LayoutDashboard, role: "readonly" },
  { to: "/markets", label: "Markets", icon: ChartCandlestick, role: "readonly" },
  { to: "/watchlists", label: "Watchlists", icon: Star, role: "standard" },
  { to: "/research", label: "Research", icon: FlaskConical, role: "readonly" },
  { to: "/forecast-performance", label: "Forecast Performance", icon: LineChart, role: "readonly" },
  { to: "/alerts", label: "Alerts", icon: Bell, role: "standard" },
  { to: "/reports", label: "Reports", icon: FileText, role: "readonly" },
  { to: "/settings", label: "Settings", icon: Settings, role: "admin" },
];

function Logo() {
  return (
    <div className="flex items-center gap-2 px-2">
      <svg width="28" height="28" viewBox="0 0 32 32" aria-hidden>
        <path d="M5 26V17M12 26V12M19 26V15M26 26V7" stroke="#34d399" strokeWidth="3.2" strokeLinecap="round" />
      </svg>
      <span className="text-lg font-bold tracking-tight">Market<span className="text-up">Lens</span></span>
    </div>
  );
}

function Sidebar() {
  const { can } = useAuth();
  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-ink-700 bg-ink-900 px-3 py-5 md:flex">
      <Logo />
      <nav aria-label="Main" className="mt-8 flex flex-col gap-1">
        {NAV.filter((n) => can(n.role)).map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} end={to === "/"}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${isActive ? "bg-accent/20 text-white ring-1 ring-accent/40" : "text-ink-300 hover:bg-ink-800 hover:text-white"}`}>
            <Icon size={17} aria-hidden /> {label}
          </NavLink>
        ))}
      </nav>
      <div className="mt-auto rounded-xl border border-ink-700 bg-ink-800 p-3 text-xs leading-relaxed text-ink-400">
        <BookOpen size={14} className="mb-1 text-ink-300" aria-hidden />
        Research and decision support only. Not investment advice. Forecasts are uncertain.
      </div>
    </aside>
  );
}

function SearchBox() {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const navigate = useNavigate();
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const close = (e: MouseEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const { data = [] } = useQuery({
    queryKey: ["search", debounced],
    queryFn: () => api.search(debounced),
    enabled: debounced.length > 0,
  });

  const choose = (i: Instrument) => {
    navigate(`/instruments/${i.id}`);
    setQ("");
    setOpen(false);
  };

  return (
    <div ref={boxRef} className="relative w-full max-w-md">
      <Search size={16} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-400" />
      <input
        role="combobox" aria-expanded={open && data.length > 0} aria-controls="search-results" aria-label="Search instruments"
        placeholder="Search stocks, ETFs, crypto…" value={q}
        onChange={(e) => { setQ(e.target.value); setOpen(true); setActive(0); }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, data.length - 1)); }
          if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
          if (e.key === "Enter" && data[active]) choose(data[active]);
          if (e.key === "Escape") setOpen(false);
        }}
        className="w-full rounded-xl border border-ink-700 bg-ink-800 py-2.5 pl-9 pr-3 text-sm placeholder:text-ink-400 focus:border-accent focus:outline-none"
      />
      {open && debounced && (
        <ul id="search-results" role="listbox"
          className="absolute z-30 mt-2 max-h-80 w-full overflow-auto rounded-xl border border-ink-700 bg-ink-900 p-1 shadow-2xl">
          {data.length === 0 && <li className="px-3 py-2 text-sm text-ink-400">No instruments match “{debounced}”.</li>}
          {data.map((i, idx) => (
            <li key={i.id} role="option" aria-selected={idx === active}
              onMouseDown={() => choose(i)} onMouseEnter={() => setActive(idx)}
              className={`flex cursor-pointer items-center justify-between rounded-lg px-3 py-2 text-sm ${idx === active ? "bg-ink-700" : ""}`}>
              <span><span className="font-semibold">{i.symbol}</span> <span className="text-ink-300">{i.name}</span></span>
              <span className="text-[11px] uppercase text-ink-400">{i.asset_class === "equity" && i.exchange ? `${i.exchange} · ` : ""}{i.asset_class}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function DemoBanner() {
  const { data } = useQuery({ queryKey: ["data-status"], queryFn: api.dataStatus, staleTime: 60_000 });
  if (!data?.demo_mode) return null;
  const symbols = data.demo_instruments;
  const shown = symbols.slice(0, 8).join(", ") + (symbols.length > 8 ? ` and ${symbols.length - 8} more` : "");
  return (
    <div role="note" className="border-b border-warn/30 bg-warn/10 px-6 py-1.5 text-center text-xs text-warn">
      <strong>DEMO DATA</strong> — {shown} {symbols.length === 1 ? "uses" : "use"} synthetic prices from the mock
      provider because no enabled real data source covers {symbols.length === 1 ? "it" : "them"}. Not real market data.
    </div>
  );
}

/** Closes when clicking outside or pressing Escape. */
function Popover({ button, label, children }: { button: ReactNode; label: string; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button type="button" aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}
        className="relative flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-ink-300 hover:bg-ink-800 hover:text-white">
        {button}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-96 max-w-[90vw] rounded-xl border border-ink-700 bg-ink-900 p-3 shadow-2xl">
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}

function NotificationBell() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const notes = useQuery({ queryKey: ["notifications"], queryFn: () => monitoring.notifications(), refetchInterval: 60_000 });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({ mutationFn: monitoring.markRead, onSuccess: refresh });
  const readAll = useMutation({ mutationFn: monitoring.markAllRead, onSuccess: refresh });
  const unread = notes.data?.unread ?? 0;
  return (
    <Popover label={unread ? `Notifications, ${unread} unread` : "Notifications"} button={
      <>
        <Bell size={18} aria-hidden />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-down px-1 text-center text-[10px] font-bold leading-4 text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </>
    }>
      {(close) => (
        <>
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Notifications</h2>
            {unread > 0 && <button className="text-xs text-accent-soft hover:underline" onClick={() => readAll.mutate()}>Mark all read</button>}
          </div>
          {notes.data?.items.length ? (
            <ul className="max-h-96 space-y-1 overflow-auto">
              {notes.data.items.slice(0, 20).map((n) => (
                <li key={n.id}>
                  <button type="button" className={`w-full rounded-lg p-2 text-left text-sm hover:bg-ink-800 ${n.read_at ? "text-ink-400" : ""}`}
                    onClick={() => { if (!n.read_at) read.mutate(n.id); if (n.link) navigate(n.link); close(); }}>
                    <span className="flex items-start gap-2">
                      {!n.read_at && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-accent" aria-label="Unread" />}
                      <span className="min-w-0">
                        <span className="block font-medium">{n.title}</span>
                        <span className="block text-xs text-ink-300">{n.body}</span>
                        <span className="block text-[11px] text-ink-400">When {n.trigger_condition} · {formatUtc(n.created_at)}</span>
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : <p className="py-4 text-center text-sm text-ink-400">No notifications yet.</p>}
          <Link to="/alerts" onClick={close} className="mt-2 block text-center text-xs text-accent-soft hover:underline">Manage alerts</Link>
        </>
      )}
    </Popover>
  );
}

function UserMenu() {
  const { user, signOut } = useAuth();
  const [changing, setChanging] = useState(false);
  return (
    <Popover label="Account" button={<><CircleUser size={18} aria-hidden /><span className="hidden sm:inline">{user.name}</span></>}>
      {(close) => (
        <div className="space-y-3 text-sm">
          <div>
            <p className="font-medium">{user.name}</p>
            <p className="text-xs text-ink-400">{user.email} · {user.role}</p>
          </div>
          {changing ? (
            <ChangePasswordForm onDone={() => { setChanging(false); close(); }} />
          ) : (
            <button className="text-accent-soft hover:underline" onClick={() => setChanging(true)}>Change password</button>
          )}
          <button className="flex items-center gap-2 rounded-lg border border-ink-600 px-3 py-1.5 hover:bg-ink-700" onClick={signOut}>
            <LogOut size={14} aria-hidden /> Sign out
          </button>
        </div>
      )}
    </Popover>
  );
}

export function Layout() {
  return (
    <div className="flex h-full">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <DemoBanner />
        <header className="flex items-center gap-4 border-b border-ink-700 bg-ink-900/60 px-6 py-3">
          <SearchBox />
          <div className="ml-auto flex items-center gap-1">
            <NotificationBell />
            <UserMenu />
          </div>
        </header>
        <main className="flex-1 overflow-y-auto bg-ink-900 px-6 py-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
