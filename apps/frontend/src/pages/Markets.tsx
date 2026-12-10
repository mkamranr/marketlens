import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Sparkline } from "../components/Sparkline";
import { Card, Change, ErrorState, Loading } from "../components/ui";
import { formatPrice, formatUtc, priceUnit } from "../lib/format";
import { api, type AssetClass, type SnapshotItem } from "../services/api";

const GROUPS: { key: AssetClass; label: string }[] = [
  { key: "index", label: "Indices" },
  { key: "equity", label: "Equities" },
  { key: "etf", label: "ETFs" },
  { key: "crypto", label: "Crypto" },
  { key: "forex", label: "Forex" },
  { key: "commodity", label: "Commodities" },
];

function Table({ items }: { items: SnapshotItem[] }) {
  const navigate = useNavigate();
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs uppercase tracking-wide text-ink-400">
          <th className="pb-2 font-medium">Instrument</th>
          <th className="pb-2 text-right font-medium">Price</th>
          <th className="pb-2 text-right font-medium">Change</th>
          <th className="hidden pb-2 text-right font-medium md:table-cell">30-session trend</th>
          <th className="hidden pb-2 text-right font-medium lg:table-cell">As of</th>
        </tr>
      </thead>
      <tbody>
        {items.map(({ instrument: i, quote: q, sparkline }) => (
          <tr key={i.id} tabIndex={0} onClick={() => navigate(`/instruments/${i.id}`)}
            onKeyDown={(e) => e.key === "Enter" && navigate(`/instruments/${i.id}`)}
            className="cursor-pointer border-t border-ink-700 hover:bg-ink-700/40">
            <td className="py-2.5">
              <p className="font-semibold">{i.symbol}
                {q.freshness_status === "demo" && <span className="ml-1.5 text-[10px] font-semibold tracking-wide text-warn">DEMO</span>}</p>
              <p className="text-xs text-ink-400">{i.name}{i.asset_class === "equity" && <> · {i.exchange}</>}</p>
            </td>
            <td className="text-right tabular-nums">{formatPrice(q.price, priceUnit(i))} <span className="text-xs text-ink-400">{priceUnit(i)}</span></td>
            <td className="text-right"><Change fraction={q.change_pct} /></td>
            <td className="hidden text-right md:table-cell"><span className="inline-block"><Sparkline values={sparkline} width={100} height={28} /></span></td>
            <td className="hidden text-right text-xs text-ink-400 lg:table-cell">{formatUtc(q.market_timestamp)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Markets() {
  const { data, error, isLoading } = useQuery({ queryKey: ["snapshot", "all"], queryFn: () => api.snapshot() });
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Markets</h1>
        <p className="text-sm text-ink-400">All supported instruments. Change is versus the previous session close.</p>
      </div>
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : (
        <div className="grid gap-6 xl:grid-cols-2">
          {GROUPS.map((g) => {
            const items = data!.filter((d) => d.instrument.asset_class === g.key);
            return items.length ? <Card key={g.key} title={g.label}><Table items={items} /></Card> : null;
          })}
        </div>
      )}
    </div>
  );
}
