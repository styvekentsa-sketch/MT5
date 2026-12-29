import { CalendarDays, ChevronDown, RefreshCw, Rss, ServerCog, Webhook } from "lucide-react";
import { useState } from "react";
import type { FeedKind, FeedSource, FeedStatus } from "../../api/types";
import { formatTime, timeAgo } from "../../lib/format";
import { GlassCard, Skeleton } from "../ui/GlassCard";

const STATUS: Record<FeedStatus, { label: string; dot: string; text: string; rank: number }> = {
  error: { label: "Erreur", dot: "bg-rose-500", text: "text-rose-300", rank: 0 },
  pending: { label: "En attente", dot: "bg-slate-400", text: "text-slate-300", rank: 1 },
  ok: { label: "OK", dot: "bg-emerald-400", text: "text-emerald-300", rank: 2 },
  disabled: { label: "Désactivé", dot: "bg-slate-600", text: "text-slate-500", rank: 3 },
};

const KIND_ICON: Record<FeedKind, typeof Rss> = { rss: Rss, calendar: CalendarDays, webhook: Webhook };
const KIND_RANK: Record<FeedKind, number> = { calendar: 0, webhook: 1, rss: 2 };
// Mobile : liste repliée au-delà de ce nombre (les sources en erreur restent toujours visibles)
const COLLAPSED_COUNT = 6;

interface SourcesStripProps {
  sources: FeedSource[] | null;
  lastUpdated: Date | null;
  onRefresh: () => void;
}

function SourceRow({ source, className = "" }: { source: FeedSource; className?: string }) {
  const Icon = KIND_ICON[source.kind];
  const status = STATUS[source.status];
  const error = source.status === "error";
  return (
    <li
      className={`flex min-w-0 items-center gap-2.5 border-r border-b border-line px-4 py-2.5 sm:px-5 ${error ? "bg-rose-500/5" : ""} ${className}`}
      title={[source.url, source.next_fetch ? `prochaine lecture ${timeAgo(source.next_fetch)}` : null, source.detail]
        .filter(Boolean)
        .join("\n") || undefined}
    >
      <span className={`size-2 shrink-0 rounded-full ${status.dot}`} aria-label={status.label} />
      <Icon className="size-3.5 shrink-0 text-slate-500" aria-hidden />
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13px] font-medium text-slate-200">{source.name}</div>
        <div className={`truncate font-mono text-[10px] ${error ? "text-rose-300" : "text-slate-500"}`}>
          {error && source.detail
            ? source.detail
            : source.last_fetch
              ? `lu ${timeAgo(source.last_fetch)}`
              : "aucune lecture"}
        </div>
      </div>
      <span className="shrink-0 font-mono text-xs text-slate-300 tabular-nums" title="Éléments lus">
        {source.items}
      </span>
    </li>
  );
}

/** Sources lues par le bot : une ligne dense par source, erreurs en tête, synthèse dans le bandeau. */
export function SourcesStrip({ sources, lastUpdated, onRefresh }: SourcesStripProps) {
  const [expanded, setExpanded] = useState(false);
  const sorted = [...(sources ?? [])].sort(
    (a, b) => STATUS[a.status].rank - STATUS[b.status].rank || KIND_RANK[a.kind] - KIND_RANK[b.kind] || a.name.localeCompare(b.name),
  );
  const ok = sorted.filter((s) => s.status === "ok").length;
  const errors = sorted.filter((s) => s.status === "error").length;
  const items = sorted.reduce((sum, s) => sum + s.items, 0);
  const hidden = Math.max(0, sorted.length - Math.max(COLLAPSED_COUNT, errors));

  return (
    <GlassCard
      title="Sources de données"
      icon={<ServerCog className="size-4" />}
      actions={
        <span className="flex items-center gap-3 text-xs text-slate-400">
          {sources && (
            <span className="font-mono tabular-nums">
              <span className="text-emerald-300">{ok}</span>/{sorted.length} OK
              {errors > 0 && <span className="text-rose-300"> · {errors} en erreur</span>}
              <span className="hidden sm:inline"> · {items} éléments</span>
            </span>
          )}
          <span className="hidden sm:inline">{formatTime(lastUpdated)}</span>
          <button
            type="button"
            onClick={onRefresh}
            className="grid size-9 place-items-center rounded-md text-slate-400 hover:bg-line hover:text-slate-100"
            aria-label="Rafraîchir les sources"
          >
            <RefreshCw className="size-4" />
          </button>
        </span>
      }
    >
      {sources === null ? (
        <div className="grid gap-3 p-4 sm:grid-cols-2 sm:p-5 xl:grid-cols-4">
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} className="h-9" />
          ))}
        </div>
      ) : (
        <>
          {/* filets : bordures droite / bas de chaque ligne, les dernières masquées par la marge négative */}
          <ul className="-mr-px -mb-px grid sm:grid-cols-2 xl:grid-cols-4 2xl:grid-cols-5" aria-label="Sources de données">
            {sorted.map((source, i) => (
              <SourceRow
                key={`${source.kind}-${source.url ?? source.name}`}
                source={source}
                className={!expanded && i >= sorted.length - hidden ? "max-sm:hidden" : ""}
              />
            ))}
          </ul>
          {hidden > 0 && (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className="flex h-10 w-full items-center justify-center gap-1.5 border-t border-line text-xs text-slate-400 hover:bg-surface-2 sm:hidden"
            >
              <ChevronDown className={`size-3.5 transition ${expanded ? "rotate-180" : ""}`} aria-hidden />
              {expanded ? "Réduire" : `Afficher les ${hidden} autres sources`}
            </button>
          )}
        </>
      )}
    </GlassCard>
  );
}
