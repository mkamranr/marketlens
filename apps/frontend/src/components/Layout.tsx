import { useQuery } from "@tanstack/react-query";
import {
  Bell, BookOpen, ChartCandlestick, FileText, FlaskConical, LayoutDashboard, LineChart, Search, Settings, Star,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, type Instrument } from "../services/api";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard },
  { to: "/markets", label: "Markets", icon: ChartCandlestick },
  { to: "/watchlists", label: "Watchlists", icon: Star },
  { to: "/research", label: "Research", icon: FlaskConical },
  { to: "/forecast-performance", label: "Forecast Performance", icon: LineChart },
  { to: "/alerts", label: "Alerts", icon: Bell },
  { to: "/reports", label: "Reports", icon: FileText },
  { to: "/settings", label: "Settings", icon: Settings },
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
  return (
    <aside className="hidden w-60 shrink-0 flex-col border-r border-ink-700 bg-ink-900 px-3 py-5 md:flex">
      <Logo />
      <nav aria-label="Main" className="mt-8 flex flex-col gap-1">
        {NAV.map(({ to, label, icon: Icon }) => (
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
              <span className="text-[11px] uppercase text-ink-400">{i.asset_class}</span>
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
  return (
    <div role="note" className="border-b border-warn/30 bg-warn/10 px-6 py-1.5 text-center text-xs text-warn">
      <strong>DEMO DATA</strong> — prices and charts are synthetic, generated by the mock provider for development.
      They are not real market data.
    </div>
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
        </header>
        <main className="flex-1 overflow-y-auto bg-ink-900 px-6 py-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
