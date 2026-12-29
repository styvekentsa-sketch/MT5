import { useCallback, useEffect, useMemo, useState } from "react";
import { api, canQuery, errorMessage, scopedConnection, type ApiError, type Connection } from "./api/client";
import type { AnalysisSetup, MT5LoginRequest } from "./api/types";
import { AccountOverview } from "./components/AccountOverview";
import { AccountsBar } from "./components/AccountsBar";
import { ConnectionBanner } from "./components/ConnectionBanner";
import { ControlPanel } from "./components/ControlPanel";
import { CycleOutcomes } from "./components/CycleOutcomes";
import { DecisionJournal, type DecisionFilter } from "./components/DecisionJournal";
import { MT5LoginDialog } from "./components/MT5LoginDialog";
import { MarketContextPanel } from "./components/MarketContextPanel";
import { DataFeedsPage } from "./components/data/DataFeedsPage";
import { LearningPanel } from "./components/data/LearningPanel";
import { MobileNav, type Tab } from "./components/MobileNav";
import { PriceChart } from "./components/Chart";
import { PerformancePanel } from "./components/PerformancePanel";
import { PositionsTable } from "./components/PositionsTable";
import { RiskLimits } from "./components/RiskLimits";
import { SentimentMonitor } from "./components/SentimentMonitor";
import { SetupsPanel } from "./components/SetupsPanel";
import { SetupJournalPanel, type JournalFilter } from "./components/SetupJournalPanel";
import { SettingsDialog } from "./components/SettingsDialog";
import { Toasts } from "./components/ui/Toasts";
import { useConnection } from "./hooks/useConnection";
import { useInstallPrompt, useMediaQuery, useOnlineStatus } from "./hooks/useDevice";
import { usePolling } from "./hooks/usePolling";
import { useToasts } from "./hooks/useToasts";

const LIVE_POLL_MS = 2_500;
// Compte et positions : chaque seconde, pour suivre le P/L des micro-trades au centime près
const PNL_POLL_MS = 1_000;
// Les actualités sont rafraîchies côté bot toutes les NEWS_REFRESH_INTERVAL_SECONDS (300 s par défaut)
const SENTIMENT_POLL_MS = 60_000;
const ACCOUNTS_POLL_MS = 5_000;
const SELECTED_ACCOUNT_KEY = "mt5bot.account";
// Page « Données » : interrogée uniquement quand elle est affichée
const DATA_FEEDS_POLL_MS = 30_000;
const WEBHOOKS_POLL_MS = 5_000;
const LEARNING_POLL_MS = 15_000;
const SESSION_POLL_MS = 10_000;
// Journal des décisions : suit le moteur tour par tour (interrogé seulement quand le panneau est affiché)
const DECISIONS_POLL_MS = 5_000;
const DECISIONS_LIMIT = 50;
// Mode analyste : l'analyse des setups est mise en cache 15 s côté serveur
const SETUPS_POLL_MS = 30_000;
// Journal des setups (SQLite côté bot) : vue « Analyse » uniquement
const JOURNAL_POLL_MS = 30_000;
const JOURNAL_LIMIT = 30;
const RISK_POLL_MS = 10_000;
const PERFORMANCE_POLL_MS = 60_000;

const TABS = ["account", "positions", "news", "engine", "analysis", "data"] as const satisfies readonly Tab[];

const VIEW_TABS = [
  { label: "Trading", tab: "account" },
  { label: "Analyse", tab: "analysis" },
  { label: "Données", tab: "data" },
] as const;

export default function App() {
  const { connection, save, forgetKey } = useConnection();
  const { toasts, push, dismiss } = useToasts();
  const installState = useInstallPrompt();
  const online = useOnlineStatus();
  const [settingsOpen, setSettingsOpen] = useState(false);
  // Vue initiale lue dans l'adresse (#analysis, #data...) : les vues peuvent être mises en favori
  const [tab, setTab] = useState<Tab>(() => {
    const hash = window.location.hash.slice(1);
    return (TABS as readonly string[]).includes(hash) ? (hash as Tab) : "account";
  });
  useEffect(() => {
    const next = tab === "account" ? window.location.pathname + window.location.search : `#${tab}`;
    window.history.replaceState(null, "", next);
  }, [tab]);
  // Sans clé, l'adresse de la page est tentée : accès en lecture seule fourni par le serveur du dashboard
  // (DASHBOARD_AUTO_VIEWER) ; sinon l'API répond 401 et la fenêtre de connexion s'ouvre.
  const enabled = canQuery(connection);

  // Multi-comptes : la passerelle liste les comptes ; une API de compte unique répond 404 (pas de sélecteur)
  const [accountsUnsupported, setAccountsUnsupported] = useState(false);
  const accountsPoll = usePolling(
    useCallback((s: AbortSignal) => api.accounts(connection, s), [connection]),
    ACCOUNTS_POLL_MS,
    enabled && !accountsUnsupported,
    connection.baseUrl,
  );
  useEffect(() => {
    if (accountsPoll.error?.status === 404) setAccountsUnsupported(true);
  }, [accountsPoll.error]);
  useEffect(() => setAccountsUnsupported(false), [connection]);
  const accountList = accountsPoll.data?.accounts ?? [];
  const multiAccount = accountList.length > 0;
  const [selectedAccount, setSelectedAccount] = useState<string>(() => {
    try {
      return localStorage.getItem(SELECTED_ACCOUNT_KEY) ?? "";
    } catch {
      return "";
    }
  });
  useEffect(() => {
    if (multiAccount && !accountList.some((a) => a.id === selectedAccount)) setSelectedAccount(accountList[0].id);
  }, [multiAccount, accountList, selectedAccount]);
  const selectAccount = (id: string) => {
    setSelectedAccount(id);
    try {
      localStorage.setItem(SELECTED_ACCOUNT_KEY, id);
    } catch {
      // mémorisation facultative
    }
  };
  const activeAccount = accountList.find((a) => a.id === selectedAccount);
  // Toutes les données et actions visent le compte sélectionné (ou l'API du compte unique)
  // Dépend de l'identifiant (stable) et non de l'objet compte, renouvelé à chaque rafraîchissement :
  // sinon le graphique rechargerait tout son historique toutes les 5 s.
  const activeAccountId = multiAccount ? activeAccount?.id : undefined;
  const scoped = useMemo(
    () => (activeAccountId ? scopedConnection(connection, activeAccountId) : connection),
    [activeAccountId, connection],
  );

  const status = usePolling(
    useCallback((s: AbortSignal) => api.status(scoped, s), [scoped]),
    LIVE_POLL_MS,
    enabled,
    scoped.baseUrl,
  );
  const account = usePolling(
    useCallback((s: AbortSignal) => api.account(scoped, s), [scoped]),
    PNL_POLL_MS,
    enabled,
    scoped.baseUrl,
  );
  const positions = usePolling(
    useCallback((s: AbortSignal) => api.positions(scoped, s), [scoped]),
    PNL_POLL_MS,
    enabled,
    scoped.baseUrl,
  );
  const sentiment = usePolling(
    useCallback((s: AbortSignal) => api.sentiment(scoped, s), [scoped]),
    SENTIMENT_POLL_MS,
    enabled,
    scoped.baseUrl,
  );
  const onDataView = tab === "data";
  const onAnalysisView = tab === "analysis";
  const onTradingView = !onDataView && !onAnalysisView;
  // À partir de la tablette (md), tous les panneaux de la vue sont affichés ensemble
  const isWide = useMediaQuery("(min-width: 768px)");
  const [decisionFilter, setDecisionFilter] = useState<DecisionFilter>("all");
  const decisions = usePolling(
    useCallback(
      (s: AbortSignal) => api.botDecisions(scoped, decisionFilter, DECISIONS_LIMIT, s),
      [scoped, decisionFilter],
    ),
    DECISIONS_POLL_MS,
    enabled && onTradingView && (isWide || tab === "engine"),
    `${scoped.baseUrl}|${decisionFilter}`,
  );
  const dataFeeds = usePolling(
    useCallback((s: AbortSignal) => api.dataFeeds(scoped, s), [scoped]),
    DATA_FEEDS_POLL_MS,
    enabled && onDataView,
    scoped.baseUrl,
  );
  const session = usePolling(
    useCallback((s: AbortSignal) => api.session(scoped, s), [scoped]),
    SESSION_POLL_MS,
    enabled,
    scoped.baseUrl,
  );
  const [loginOpen, setLoginOpen] = useState(false);
  const learning = usePolling(
    useCallback((s: AbortSignal) => api.learning(scoped, s), [scoped]),
    LEARNING_POLL_MS,
    enabled && onDataView,
    scoped.baseUrl,
  );
  // Setups : panneau « Analyse » et niveaux proposés sur le graphique de la vue « Trading »
  const setups = usePolling(
    useCallback((s: AbortSignal) => api.setups(scoped, s), [scoped]),
    SETUPS_POLL_MS,
    enabled && !onDataView,
    scoped.baseUrl,
  );
  const [journalFilter, setJournalFilter] = useState<JournalFilter>("all");
  const setupJournal = usePolling(
    useCallback(
      (s: AbortSignal) => api.setupJournal(scoped, journalFilter, JOURNAL_LIMIT, s),
      [scoped, journalFilter],
    ),
    JOURNAL_POLL_MS,
    enabled && onAnalysisView,
    `${scoped.baseUrl}|${journalFilter}`,
  );
  const riskLimits = usePolling(
    useCallback((s: AbortSignal) => api.riskLimits(scoped, s), [scoped]),
    RISK_POLL_MS,
    enabled && onTradingView,
    scoped.baseUrl,
  );
  const performance = usePolling(
    useCallback((s: AbortSignal) => api.performance(scoped, s), [scoped]),
    PERFORMANCE_POLL_MS,
    enabled && onAnalysisView,
    scoped.baseUrl,
  );
  const webhookLog = usePolling(
    useCallback((s: AbortSignal) => api.webhookEvents(scoped, s), [scoped]),
    WEBHOOKS_POLL_MS,
    enabled && onDataView,
    scoped.baseUrl,
  );

  const errors = [status.error, account.error, positions.error];
  const unauthorized = errors.some((e) => e?.kind === "unauthorized");
  const bannerError: ApiError | null =
    errors.find((e) => e?.kind === "network") ?? errors.find((e) => e && e.kind !== "unauthorized") ?? null;
  const apiConnected = enabled && status.data !== null && status.error === null;
  /** Clé en lecture seule (API_VIEWER_KEY) : consultation uniquement */
  const readOnly = status.data?.access === "lecture";
  const canControl = apiConnected && !readOnly;

  const { refresh: refreshStatus } = status;
  const { refresh: refreshAccount } = account;
  const { refresh: refreshPositions } = positions;
  const { refresh: refreshSentiment } = sentiment;
  const refreshLive = useCallback(() => {
    refreshStatus();
    refreshAccount();
    refreshPositions();
  }, [refreshStatus, refreshAccount, refreshPositions]);

  // Une position s'ouvre ou se ferme : solde et P/L du jour relus aussitôt (sans attendre le tour suivant)
  const openTickets = positions.data?.map((p) => p.ticket).sort((x, y) => x - y).join(",");
  useEffect(() => {
    if (openTickets !== undefined) refreshAccount();
  }, [openTickets, refreshAccount]);

  /** Exécute une action de contrôle : toast de succès ou d'erreur, puis rafraîchissement immédiat. */
  const perform = useCallback(
    async (label: string, action: () => Promise<string>) => {
      try {
        push("success", await action());
      } catch (error) {
        push("error", `${label} : ${errorMessage(error)}`);
      } finally {
        refreshLive();
      }
    },
    [push, refreshLive],
  );

  const { refresh: refreshSession } = session;

  /** Connexion à un compte MT5 : l'erreur remonte au formulaire, le succès ferme la fenêtre. */
  const handleLogin = async (credentials: MT5LoginRequest) => {
    const result = await api.login(scoped, credentials);
    setLoginOpen(false);
    push("success", result.message || `Connecté au compte ${credentials.login}`);
    refreshSession();
    refreshLive();
  };

  const handleLogout = () =>
    perform("Déconnexion", async () => {
      const result = await api.logout(scoped);
      refreshSession();
      return result.message;
    });

  /** Bouton « Exécuter ce setup en Live » : confirmation visuelle ou motif du refus (serveur / broker). */
  const { refresh: refreshSetups } = setups;
  const handleExecuteSetup = async (setup: AnalysisSetup) => {
    try {
      const result = await api.executeSetup(scoped, setup.id);
      push(
        "success",
        `${result.message} · ${result.volume} lot @ ${result.price} · SL ${result.sl} · TP ${result.tp}`,
      );
    } catch (error) {
      push("error", `${setup.symbol} ${setup.strategy} : ${errorMessage(error)}`);
    } finally {
      refreshSetups();
      refreshLive();
    }
  };

  const handleSave = (next: Connection) => {
    save(next);
    setSettingsOpen(false);
    refreshLive();
    refreshSentiment();
  };

  const handleInstall = async () => {
    if (await installState.install()) push("success", "Application installée");
  };

  const changeTab = (next: Tab) => {
    setTab(next);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  // Mobile (< md) : un panneau à la fois (barre de navigation). À partir de `md` : vue « Trading »
  // (tous les panneaux) ou vue « Données », selon les onglets du haut.
  const panel = (id: Tab) => (tab === id ? "" : onTradingView ? "hidden md:block" : "hidden");
  const { refresh: refreshDataFeeds } = dataFeeds;
  const { refresh: refreshWebhooks } = webhookLog;

  return (
    <div className="min-h-dvh w-full overflow-x-clip text-slate-100">
      <ControlPanel
        status={status.data}
        apiConnected={apiConnected}
        readOnly={readOnly}
        lastUpdated={status.lastUpdated}
        canInstall={installState.canInstall}
        onInstall={() => void handleInstall()}
        onOpenSettings={() => setSettingsOpen(true)}
        accountLabel={multiAccount ? activeAccount?.label : undefined}
        demoAccount={account.data?.account_type === "demo" || account.data?.account_type === "paper"}
        views={VIEW_TABS.map(({ label, tab: target }) => ({
          label,
          active: target === "account" ? onTradingView : tab === target,
          onSelect: () => setTab(target),
        }))}
        onStart={() =>
          perform("Démarrage", async () => {
            const result = await api.start(scoped);
            if (!result.success) throw new Error(result.message);
            return result.message;
          })
        }
        onStop={() =>
          perform("Pause", async () => {
            const result = await api.stop(scoped);
            if (!result.success) throw new Error(result.message);
            return result.message;
          })
        }
        onSetMode={(live) => perform("Changement de mode", async () => (await api.setMode(scoped, live)).message)}
        onKillSwitch={(includeManual) =>
          perform("Kill switch", async () => {
            const result = await api.killSwitch(scoped, includeManual);
            if (result.failed > 0) {
              throw new Error(`${result.failed} clôture(s) en échec, ${result.closed} réussie(s) : vérifiez le terminal MT5`);
            }
            return result.closed > 0
              ? `${result.closed} position(s) fermée(s), moteur en pause`
              : "Aucune position à fermer, moteur en pause";
          })
        }
      />

      <main className="px-safe pb-mobile-nav mx-auto flex w-full max-w-[110rem] min-w-0 flex-col gap-4 pt-4 md:pb-8 lg:gap-5 lg:pt-5">
        <ConnectionBanner online={online} baseUrl={connection.baseUrl} error={bannerError} status={status.data} />

        {multiAccount && <AccountsBar accounts={accountList} selected={selectedAccount} onSelect={selectAccount} />}


        {onDataView && (
          <DataFeedsPage
            feeds={dataFeeds.data}
            webhooks={webhookLog.data}
            baseUrl={connection.baseUrl}
            lastUpdated={dataFeeds.lastUpdated}
            onRefresh={() => {
              refreshDataFeeds();
              refreshWebhooks();
            }}
          />
        )}
        {onDataView && (
          <LearningPanel report={learning.data} currency={account.data?.currency ?? "USD"} lastUpdated={learning.lastUpdated} />
        )}

        {onAnalysisView && (
          <div className="grid grid-cols-1 items-start gap-4 lg:gap-5 xl:grid-cols-12">
            <div className="min-w-0 xl:col-span-7">
              <SetupsPanel
                report={setups.data}
                currency={account.data?.currency ?? "USD"}
                lastUpdated={setups.lastUpdated}
                onRefresh={setups.refresh}
                onExecute={canControl ? handleExecuteSetup : undefined}
              />
            </div>
            <div className="min-w-0 xl:col-span-5">
              <SetupJournalPanel
                page={setupJournal.data}
                filter={journalFilter}
                onFilterChange={setJournalFilter}
                connection={scoped}
                lastUpdated={setupJournal.lastUpdated}
                onRefresh={setupJournal.refresh}
              />
            </div>
          </div>
        )}
        {onAnalysisView && (
          <MarketContextPanel connection={scoped} symbols={status.data?.symbols ?? []} active={enabled && onAnalysisView} />
        )}
        {onAnalysisView && (
          <PerformancePanel
            report={performance.data}
            currency={account.data?.currency ?? "USD"}
            lastUpdated={performance.lastUpdated}
          />
        )}

        <div className={panel("account")}>
          <AccountOverview
            account={account.data}
            connected={apiConnected ? (status.data?.mt5_connected ?? null) : false}
            session={session.data}
            onLogin={canControl ? () => setLoginOpen(true) : undefined}
            onLogout={canControl ? handleLogout : undefined}
          />
          <div className="mt-4 lg:mt-5">
            <RiskLimits limits={riskLimits.data} />
          </div>
        </div>

        {/*
          Mobile : une colonne. Tablette (md) : graphique pleine largeur, puis positions + moteur
          à gauche et actualités à droite. Bureau (xl) : graphique, positions et moteur sur 8/12,
          actualités sur 4/12 de toute la hauteur (disposition station de trading).
        */}
        <div className={`grid grid-cols-1 items-start gap-4 md:grid-cols-2 lg:gap-5 xl:grid-cols-12 ${onTradingView ? "" : "hidden"}`}>
            <div className={`min-w-0 md:col-span-2 xl:col-span-8 xl:col-start-1 xl:row-start-1 ${panel("positions")}`}>
              <PriceChart
                connection={scoped}
                symbols={status.data?.symbols ?? []}
                positions={positions.data}
                setups={setups.data?.setups}
                onShowSetups={() => changeTab("analysis")}
                active={enabled && onTradingView && (isWide || tab === "positions")}
              />
            </div>
            <div className={`min-w-0 md:col-start-1 md:row-start-2 xl:col-span-8 ${panel("positions")}`}>
              <PositionsTable
                positions={positions.data}
                currency={account.data?.currency ?? "USD"}
                balance={account.data?.balance ?? null}
                disabled={!canControl}
                onClose={(ticket) =>
                  perform("Clôture", async () => {
                    const result = await api.closePosition(scoped, ticket);
                    if (!result.success) throw new Error(result.message);
                    return `Position #${ticket} (${result.symbol}) fermée`;
                  })
                }
              />
            </div>
            <div className={`min-w-0 md:col-start-1 md:row-start-3 xl:col-span-8 ${panel("engine")}`}>
              <div className="flex flex-col gap-4 lg:gap-5">
                <CycleOutcomes status={status.data} />
                <DecisionJournal
                  journal={decisions.data}
                  filter={decisionFilter}
                  onFilterChange={setDecisionFilter}
                  lastUpdated={decisions.lastUpdated}
                />
              </div>
            </div>
          <div
            className={`min-w-0 md:col-start-2 md:row-span-2 md:row-start-2 xl:sticky xl:top-28 xl:col-span-4 xl:col-start-9 xl:row-span-3 xl:row-start-1 ${panel("news")}`}
          >
            <SentimentMonitor sentiment={sentiment.data} lastUpdated={sentiment.lastUpdated} onRefresh={refreshSentiment} />
          </div>
        </div>

        <footer className="hidden text-xs text-slate-600 md:block">
          API : <span className="font-mono">{connection.baseUrl}</span> · rafraîchissement {PNL_POLL_MS / 1000} s (compte, positions) · {LIVE_POLL_MS / 1000} s (moteur)
        </footer>
      </main>

      <MobileNav active={tab} positionCount={positions.data?.length ?? 0} onChange={changeTab} />

      <SettingsDialog
        open={!enabled || unauthorized || settingsOpen}
        connection={connection}
        dismissable={enabled && !unauthorized}
        error={unauthorized ? "Clé API refusée par le serveur : vérifiez API_KEY dans le .env du bot." : null}
        installState={installState}
        onSave={handleSave}
        onForgetKey={() => {
          forgetKey();
          setSettingsOpen(false);
        }}
        onClose={() => setSettingsOpen(false)}
      />
      <MT5LoginDialog
        open={loginOpen}
        defaultServer={session.data?.server}
        onSubmit={handleLogin}
        onClose={() => setLoginOpen(false)}
      />
      <Toasts toasts={toasts} onDismiss={dismiss} />
    </div>
  );
}
