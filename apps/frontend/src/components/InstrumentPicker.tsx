import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type Instrument } from "../services/api";

/** Type-ahead instrument chooser; calls onPick and clears itself. */
export function InstrumentPicker({ onPick, placeholder = "Add instrument…", label = "Find instrument" }: {
  onPick: (i: Instrument) => void;
  placeholder?: string;
  label?: string;
}) {
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);
  const { data = [] } = useQuery({ queryKey: ["search", debounced], queryFn: () => api.search(debounced), enabled: !!debounced });
  const pick = (i: Instrument) => { onPick(i); setQ(""); setDebounced(""); };
  return (
    <div className="relative w-64">
      <input aria-label={label} placeholder={placeholder} value={q} onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && data[0]) { e.preventDefault(); pick(data[0]); } if (e.key === "Escape") setQ(""); }}
        className="w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm placeholder:text-ink-400" />
      {debounced && (
        <ul role="listbox" className="absolute z-30 mt-1 max-h-64 w-full overflow-auto rounded-lg border border-ink-700 bg-ink-900 p-1 shadow-2xl">
          {data.length === 0 && <li className="px-2 py-1.5 text-sm text-ink-400">No match.</li>}
          {data.map((i) => (
            <li key={i.id} role="option" aria-selected={false} onMouseDown={() => pick(i)}
              className="cursor-pointer rounded px-2 py-1.5 text-sm hover:bg-ink-700">
              <span className="font-semibold">{i.symbol}</span> <span className="text-ink-300">{i.name}</span>
              {i.asset_class === "equity" && i.exchange && <span className="text-ink-400"> · {i.exchange}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
