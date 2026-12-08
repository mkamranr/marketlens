import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { OutlookBadge } from "../components/ReportSections";
import { RunStatusBadge, Tag } from "../components/research";
import { Card, ErrorState, FreshnessBadge, Loading } from "../components/ui";
import { formatUtc } from "../lib/format";
import { research } from "../services/api";
import { ASSET_CLASSES } from "./ForecastPerformance";

export function Reports() {
  const [assetClass, setAssetClass] = useState("");
  const reports = useQuery({ queryKey: ["reports", assetClass], queryFn: () => research.reports(assetClass || undefined) });
  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Reports</h1>
          <p className="text-sm text-ink-400">Finished research runs with their rule-based outlook, sources and methodology.</p>
        </div>
        <select aria-label="Asset class" value={assetClass} onChange={(e) => setAssetClass(e.target.value)}
          className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm">
          {ASSET_CLASSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </div>
      <Card>
        {reports.isLoading ? <Loading /> : reports.error ? <ErrorState error={reports.error} /> : reports.data!.length === 0 ? (
          <p className="text-sm text-ink-400">No reports yet. <Link to="/research" className="underline">Start a research run</Link>.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs uppercase tracking-wide text-ink-400">
                <th className="pb-2 font-medium">Instrument</th><th className="pb-2 font-medium">Outlook by horizon</th>
                <th className="pb-2 font-medium">Validation</th><th className="pb-2 font-medium">Data</th>
                <th className="pb-2 font-medium">Status</th><th className="pb-2 font-medium">Generated</th></tr></thead>
              <tbody>
                {reports.data!.map((r) => (
                  <tr key={r.run_id} className="border-t border-ink-700 align-top">
                    <td className="py-2.5 pr-3">
                      <Link to={`/research/${r.run_id}`} className="font-semibold hover:underline">{r.symbol}</Link>
                      <span className="block text-xs text-ink-400">{r.name} · {r.mode}</span>
                    </td>
                    <td className="py-2.5 pr-3">
                      {r.outlooks.length ? (
                        <ul className="space-y-1">
                          {r.outlooks.map((o) => (
                            <li key={o.horizon} className="flex flex-wrap items-center gap-2">
                              <span className="w-8 text-xs text-ink-400">{o.horizon}</span>
                              <OutlookBadge label={o.label} text={o.label_text} />
                              <span className="text-xs text-ink-400">evidence {o.evidence_quality}</span>
                            </li>
                          ))}
                        </ul>
                      ) : <span className="text-xs text-ink-400">No outlook (report v{r.schema_version})</span>}
                    </td>
                    <td className="py-2.5 pr-3">{r.validation_passed ? <Tag tone="up">passed</Tag> : <Tag tone="down">failed</Tag>}
                      {r.warnings > 0 && <span className="block text-xs text-warn">{r.warnings} warning(s)</span>}</td>
                    <td className="py-2.5 pr-3">{r.freshness_status && <FreshnessBadge status={r.freshness_status} />}</td>
                    <td className="py-2.5 pr-3"><RunStatusBadge status={r.status} /></td>
                    <td className="py-2.5 text-xs text-ink-400">{formatUtc(r.generated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
