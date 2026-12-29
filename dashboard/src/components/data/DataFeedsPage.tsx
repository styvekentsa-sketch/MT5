import type { DataFeeds, WebhookLog } from "../../api/types";
import { CalendarTimeline } from "./CalendarTimeline";
import { FeedLog } from "./FeedLog";
import { SourcesStrip } from "./SourcesStrip";
import { WebhookConsole } from "./WebhookConsole";

interface DataFeedsPageProps {
  feeds: DataFeeds | null;
  webhooks: WebhookLog | null;
  baseUrl: string;
  lastUpdated: Date | null;
  onRefresh: () => void;
}

/**
 * « Data & Scraper Monitor » : traçabilité de tout ce que le bot lit (flux RSS, calendrier,
 * webhooks). Mobile : calendrier, flux puis webhooks ; desktop : flux à gauche, le reste à droite.
 */
export function DataFeedsPage({ feeds, webhooks, baseUrl, lastUpdated, onRefresh }: DataFeedsPageProps) {
  return (
    <section className="flex flex-col gap-4 lg:gap-5" aria-label="Données ingérées">
      <SourcesStrip sources={feeds?.sources ?? null} lastUpdated={lastUpdated} onRefresh={onRefresh} />

      {/*
        Mobile : calendrier, webhooks puis flux. Tablette : calendrier | webhooks, flux dessous.
        Bureau : flux sur 8/12, calendrier et webhooks empilés à droite (colonne collante).
      */}
      <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-2 lg:gap-5 xl:grid-cols-12">
        <div className="contents xl:sticky xl:top-28 xl:col-span-4 xl:col-start-9 xl:row-start-1 xl:flex xl:flex-col xl:gap-5">
          <div className="min-w-0 md:col-start-1 md:row-start-1">
            <CalendarTimeline events={feeds?.calendar ?? null} blockWindow={feeds?.block_window_minutes ?? null} />
          </div>
          <div className="min-w-0 md:col-start-2 md:row-start-1">
            <WebhookConsole log={webhooks} baseUrl={baseUrl} />
          </div>
        </div>
        <div className="min-w-0 md:col-span-2 md:row-start-2 xl:col-span-8 xl:col-start-1 xl:row-start-1">
          <FeedLog news={feeds?.news ?? null} calendar={feeds?.calendar ?? null} symbols={feeds?.tracked_symbols ?? []} />
        </div>
      </div>
    </section>
  );
}
