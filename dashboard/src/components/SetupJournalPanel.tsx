import { ChevronRight, History, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { api, errorMessage, type Connection } from "../api/client";
import type { JournalSetup, SetupJournalPage, SetupStatus, SetupTransition } from "../api/types";
import { formatClock, formatNumber, formatTime, timeAgo } from "../lib/format";
import { Explanation } from "./SetupsPanel";
import { GlassCard, Skeleton } from "./ui/GlassCard";

export type JournalFilter = SetupStatus | "all";

const FILTERS: { value: JournalFilter; label: string }[] = [
  { value: "all", label: "Tous" },
  { value: "prêt", label: "Prêts" },
  { value: "surveillance", label: "Surveillés" },
  { value: "invalidé", label: "Refusés" },
  { value: "expiré", label: "Expirés" },
];

const STATUS_STYLE: Record<SetupStatus, string> = {
  prêt: "border-emerald-500/50 bg-emerald-500/15 text-emerald-300",
  surveillance: "border-sky-500/40 bg-sky-500/10 text-sky-200",
  invalidé: "border-rose-500/30 text-rose-300",
  expiré: "border-line text-slate-500",
};

interface SetupJournalPanelProps {
  page: SetupJournalPage | null;
  filter: JournalFilter;
  onFilterChange: (filter: JournalFilter) => void;
  connection: Connection;
  lastUpdated: Date | null;
  onRefresh: () => void;
}

/** Historique des transitions d'un setup, chargé à l'ouverture de la ligne. */
function Transitions({ connection, setupId }: { connection: Connection; setupId: string }) {
  const [items, setItems] = useState<SetupTransition[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api
      .setupTransitions(connection, setupId, controller.signal)
      .then((r) => setItems(r.transitions))
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorMessage(e));
      });
    return () => controller.abort();
  }, [connection, setupId]);
  if (error) return <p className="text-xs text-amber-300">Historique indisponible : {error}</p>;
  if (items === null) return <Skeleton className="h-8" />;
  return (
    <ol className="space-y-1 border-l border-line-strong pl-3">
      {items.map((t, i) => (
        <li key={i} className="text-[11px] text-slate-400">
          <span className="font-mono text-slate-500">{formatClock(t.at)}</span>{" "}
          <span className="font-mono text-slate-300">
            {t.from_status ?? "détecté"} → {t.to_status}
          </span>
          {t.reason && <span> · {t.reason}</span>}
        </li>
      ))}
    </ol>
  );
}

function JournalRow({ s, connection }: { s: JournalSetup; connection: Connection }) {
  const [open, setOpen] = useState(false);
  const price = (v: number | null) => (v === null ? "—" : formatNumber(v, 5));
  return (
    <li>
      <details className="group" onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary className="flex min-h-12 cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 hover:bg-surface-2 sm:px-5 [&::-webkit-details-marker]:hidden">
          <ChevronRight className="size-3.5 shrink-0 text-slate-500 transition group-open:rotate-90" aria-hidden />
          <span className="w-16 text-sm font-semibold text-slate-100">{s.symbol}</span>
          <span className={`w-10 font-mono text-[11px] uppercase ${s.side === "BUY" ? "text-emerald-300" : "text-rose-300"}`}>
            {s.side === "BUY" ? "Achat" : "Vente"}
          </span>
          <span className={`rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase ${STATUS_STYLE[s.status]}`}>
            {s.status}
          </span>
          <span className="font-mono text-[11px] text-slate-400">{s.strategy}</span>
          <span className="hidden font-mono text-[11px] text-slate-500 tabular-nums md:inline">
            {price(s.entry_price)} · SL {price(s.stop_loss)} · TP {price(s.take_profit)}
            {s.net_reward_risk !== null && ` · R ${formatNumber(s.net_reward_risk, 2)}`}
          </span>
          <span className="ml-auto font-mono text-[11px] text-slate-500" title={s.last_seen_at}>
            {timeAgo(s.last_seen_at)}
          </span>
          {s.reason && (
            <span className="basis-full truncate pl-6 text-xs text-slate-400" title={s.reason}>
              {s.reason}
            </span>
          )}
        </summary>
        <div className="space-y-3 px-4 pb-4 pl-10 sm:px-5 sm:pl-11">
          <p className="font-mono text-[11px] text-slate-500 tabular-nums md:hidden">
            {price(s.entry_price)} · SL {price(s.stop_loss)} · TP {price(s.take_profit)}
          </p>
          {open && <Transitions connection={connection} setupId={s.id} />}
          <Explanation text={s.explanation} />
        </div>
      </details>
    </li>
  );
}

/**
 * Journal des setups : chaque proposition, retenue ou refusée, avec son motif et ses
 * transitions (surveillance → prêt → expiré / invalidé). Persisté en SQLite côté bot.
 */
export function SetupJournalPanel({ page, filter, onFilterChange, connection, lastUpdated, onRefresh }: SetupJournalPanelProps) {
  return (
    <GlassCard
      title="Journal des setups"
      icon={<History className="size-4" />}
      actions={
        <span className="flex items-center gap-3 text-xs text-slate-400">
          {page && <span className="font-mono tabular-nums">{page.total} au total</span>}
          <span className="hidden sm:inline">{formatTime(lastUpdated)}</span>
          <button
            type="button"
            onClick={onRefresh}
            className="grid size-9 place-items-center rounded-md text-slate-400 hover:bg-line hover:text-slate-100"
            aria-label="Rafraîchir le journal"
          >
            <RefreshCw className="size-4" />
          </button>
        </span>
      }
    >
      <div className="flex gap-1 overflow-x-auto border-b border-line px-4 py-2 sm:px-5" role="group" aria-label="Filtrer par statut">
        {FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            aria-pressed={filter === f.value}
            onClick={() => onFilterChange(f.value)}
            className={`h-8 shrink-0 rounded px-3 text-xs font-medium transition ${
              filter === f.value ? "bg-surface-2 text-white ring-1 ring-line-strong" : "text-slate-400 hover:text-slate-100"
            }`}
          >
            {f.label}
          </button>
        ))}
      </div>
      {page === null ? (
        <div className="space-y-2 p-4 sm:p-5">
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </div>
      ) : page.items.length === 0 ? (
        <p className="px-4 py-6 text-sm text-slate-400 sm:px-5">
          Aucun setup journalisé{filter === "all" ? "" : " pour ce statut"}. Chaque proposition des stratégies, même
          refusée, apparaîtra ici avec son motif.
        </p>
      ) : (
        <ul className="divide-y divide-line">
          {page.items.map((s) => (
            <JournalRow key={s.id} s={s} connection={connection} />
          ))}
        </ul>
      )}
    </GlassCard>
  );
}
