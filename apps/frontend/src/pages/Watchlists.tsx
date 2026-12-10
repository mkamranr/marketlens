import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { InstrumentPicker } from "../components/InstrumentPicker";
import { OutlookBadge } from "../components/ReportSections";
import { Card, Change, ErrorState, FreshnessBadge, Loading } from "../components/ui";
import { formatMoney, formatUtc, priceUnit } from "../lib/format";
import { monitoring, type Watchlist } from "../services/api";

const btn = "rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-700 disabled:opacity-50";
const icon = "rounded p-1 text-ink-400 hover:bg-ink-700 hover:text-white";

function WatchlistCard({ wl }: { wl: Watchlist }) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["watchlists"] });
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(wl.name);
  const add = useMutation({ mutationFn: (iid: string) => monitoring.addItem(wl.id, iid), onSuccess: refresh });
  const remove = useMutation({ mutationFn: (iid: string) => monitoring.removeItem(wl.id, iid), onSuccess: refresh });
  const rename = useMutation({ mutationFn: () => monitoring.renameWatchlist(wl.id, name), onSuccess: () => { setRenaming(false); refresh(); } });
  const del = useMutation({ mutationFn: () => monitoring.deleteWatchlist(wl.id), onSuccess: refresh });
  const error = add.error ?? remove.error ?? rename.error ?? del.error;

  return (
    <Card
      title={renaming ? (
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); rename.mutate(); }}>
          <input aria-label="Watchlist name" value={name} onChange={(e) => setName(e.target.value)} maxLength={100}
            className="rounded-lg border border-ink-700 bg-ink-900 px-2 py-1 text-sm" />
          <button className={btn} disabled={!name.trim()}>Save</button>
          <button type="button" className={btn} onClick={() => { setRenaming(false); setName(wl.name); }}>Cancel</button>
        </form>
      ) : (
        <span className="flex items-center gap-2">{wl.name}
          <button className={icon} aria-label={`Rename ${wl.name}`} onClick={() => setRenaming(true)}><Pencil size={14} /></button>
        </span>
      )}
      actions={
        <div className="flex items-center gap-2">
          <InstrumentPicker onPick={(i) => add.mutate(i.id)} />
          <button className={icon} aria-label={`Delete ${wl.name}`}
            onClick={() => { if (confirm(`Delete watchlist “${wl.name}”?`)) del.mutate(); }}><Trash2 size={16} /></button>
        </div>
      }>
      {error && <p role="alert" className="mb-2 text-sm text-down">{(error as Error).message}</p>}
      {wl.items.length === 0 ? (
        <p className="text-sm text-ink-400">Empty. Add instruments with the search box above.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="pb-2 font-medium">Instrument</th>
                <th className="pb-2 text-right font-medium">Last</th>
                <th className="pb-2 text-right font-medium">Change</th>
                <th className="pb-2 pl-4 font-medium">Data</th>
                <th className="pb-2 font-medium">Latest research outlook</th>
                <th className="pb-2"><span className="sr-only">Remove</span></th>
              </tr>
            </thead>
            <tbody>
              {wl.items.map(({ instrument: i, quote, latest_research: r }) => (
                <tr key={i.id} className="border-t border-ink-700 align-top">
                  <td className="py-2">
                    <Link to={`/instruments/${i.id}`} className="font-semibold hover:underline">{i.symbol}</Link>
                    <span className="block text-xs text-ink-400">{i.name}</span>
                  </td>
                  <td className="py-2 text-right tabular-nums">{quote ? formatMoney(quote.price, priceUnit(i)) : "—"}</td>
                  <td className="py-2 text-right">{quote ? <Change fraction={quote.change_pct} /> : "—"}</td>
                  <td className="py-2 pl-4">
                    {quote ? <><FreshnessBadge status={quote.freshness_status} /><span className="block text-[11px] text-ink-400">{formatUtc(quote.market_timestamp)}</span></>
                      : <span className="text-xs text-ink-400">Not synced yet</span>}
                  </td>
                  <td className="py-2">
                    {r ? (
                      <>
                        <div className="flex flex-wrap gap-1">
                          {r.outlooks.map((o) => <span key={o.horizon} className="flex items-center gap-1 text-xs text-ink-400">{o.horizon}<OutlookBadge label={o.label} text={o.label_text} /></span>)}
                        </div>
                        <Link to={`/research/${r.run_id}`} className="text-[11px] text-ink-400 hover:underline">{r.generated_at ? formatUtc(r.generated_at) : r.status}</Link>
                      </>
                    ) : <span className="text-xs text-ink-400">No research yet</span>}
                  </td>
                  <td className="py-2 text-right">
                    <button className={icon} aria-label={`Remove ${i.symbol}`} onClick={() => remove.mutate(i.id)}><X size={14} /></button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export function Watchlists() {
  const qc = useQueryClient();
  const lists = useQuery({ queryKey: ["watchlists"], queryFn: monitoring.watchlists, refetchInterval: 120_000 });
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => monitoring.createWatchlist(name.trim()),
    onSuccess: () => { setName(""); qc.invalidateQueries({ queryKey: ["watchlists"] }); },
  });
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Watchlists</h1>
          <p className="text-sm text-ink-400">
            Track instruments with their latest price and research outlook. Set <Link to="/alerts" className="text-accent-soft hover:underline">alerts</Link> to be notified of changes.
          </p>
        </div>
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <input aria-label="New watchlist name" placeholder="New watchlist name" value={name} maxLength={100}
            onChange={(e) => setName(e.target.value)} className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm" />
          <button className="rounded-lg bg-accent px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50" disabled={!name.trim() || create.isPending}>Create</button>
        </form>
      </div>
      {create.error && <p role="alert" className="text-sm text-down">{(create.error as Error).message}</p>}
      {lists.isLoading ? <Loading /> : lists.error ? <ErrorState error={lists.error} /> :
        lists.data!.length === 0 ? <Card><p className="text-sm text-ink-400">You have no watchlists yet. Create one above.</p></Card> :
          lists.data!.map((wl) => <WatchlistCard key={wl.id} wl={wl} />)}
    </div>
  );
}
