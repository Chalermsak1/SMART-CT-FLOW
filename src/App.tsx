import { lazy, useEffect, useState } from 'react';
import { BackendLive } from './components/backend/BackendLive';
import { BackendProvider } from './components/backend/BackendProvider';
import { ConnectionStatus } from './components/backend/ConnectionStatus';
import { DowntimePrint } from './components/backend/DowntimePrint';
import { LoginDialog } from './components/backend/LoginDialog';
import { LiveOrchestrator } from './components/dashboard/LiveOrchestrator';
import { Header } from './components/layout/Header';
import type { TabId } from './components/layout/Header';
import { TabPanel } from './components/layout/TabPanel';
import { ToastProvider } from './components/layout/Toasts';
import { useBackend } from './hooks/useBackend';
import { LIVE_SPEEDS, useDigitalTwin, useLiveOrchestrator } from './hooks/useSimulation';
import { LanguageProvider, useT } from './i18n';
import { BACKEND_SPEEDS, useSimMinute } from './lib/backendView';
import { CLINICAL } from './lib/build';

// The Twin (charts) and Predictor views are code-split: their code loads on first visit, not with the Live view.
const DigitalTwin = lazy(() => import('./components/simulator/DigitalTwin').then((m) => ({ default: m.DigitalTwin })));
const AIPredictor = lazy(() => import('./components/analytics/AIPredictor').then((m) => ({ default: m.AIPredictor })));

function Shell() {
  const [tab, setTab] = useState<TabId>('live');
  const be = useBackend();
  const { t } = useT();
  const server = be.mode === 'backend';
  // Both simulations live at the app root so state survives tab switches. The in-browser
  // simulation is the offline demo; it is paused while the server drives the Live view.
  const live = useLiveOrchestrator();
  const twin = useDigitalTwin();
  const { play, pause } = live.clock;
  useEffect(() => {
    if (be.mode === 'demo' && !CLINICAL) play();
    else pause();
  }, [be.mode, play, pause]);
  const serverMinute = useSimMinute(server ? be.snapshot : null, be.receivedAt);
  const snapClock = be.snapshot?.clock;
  const speedLabel = server ? (BACKEND_SPEEDS.find((s) => s.speed === snapClock?.speed)?.label ?? `${snapClock?.speed ?? ''}×`) : (LIVE_SPEEDS.find((s) => s.rate === live.clock.rate)?.label ?? '');
  const singleView = server && (be.user?.hospital_role === 'referring' || be.snapshot?.scope === 'referring');
  const effectiveTab: TabId = singleView ? 'live' : tab;

  return (
    <div className="min-h-screen">
      <Header
        tab={effectiveTab}
        onTab={setTab}
        liveTime={server && snapClock ? serverMinute : live.clock.time}
        liveRunning={server ? !!snapClock?.running : live.clock.running}
        speedLabel={speedLabel}
        status={
          <>
            <DowntimePrint />
            <ConnectionStatus />
          </>
        }
        singleView={singleView}
      />
      <main className="mx-auto max-w-[1440px] px-3 pb-16 pt-5 sm:px-5 sm:pt-6 lg:px-8">
        <div role="tabpanel" id="panel-live" aria-labelledby={singleView ? undefined : 'tab-live'} hidden={effectiveTab !== 'live'}>
          {server ? (
            <BackendLive />
          ) : CLINICAL ? (
            be.mode === 'demo' && (
              <div role="alert" className="mx-auto max-w-xl rounded-3xl bg-white p-8 text-center shadow-(--shadow-card) ring-1 ring-black/[0.05]">
                <h1 className="text-[18px] font-semibold text-ink">{t('clinical.serverDown')}</h1>
                <p className="mt-2 text-[13.5px] text-muted">{t('clinical.serverDownHelp')}</p>
              </div>
            )
          ) : (
            <LiveOrchestrator live={live} />
          )}
        </div>
        {!singleView && !CLINICAL && (
          <>
            <TabPanel id="twin" active={effectiveTab === 'twin'}>
              <DigitalTwin twin={twin} active={effectiveTab === 'twin'} />
            </TabPanel>
            <TabPanel id="predictor" active={effectiveTab === 'predictor'}>
              <AIPredictor comparison={twin.comparison} insights={twin.insights} seed={twin.config.seed} patients={twin.config.dailyPatients} />
            </TabPanel>
          </>
        )}
        <footer className="mt-10 border-t border-black/[0.06] pt-5 text-center text-[11.5px] leading-relaxed text-subtle">
          {t('footer.disclaimer')} ({server || CLINICAL ? t('footer.server') : t('footer.offline')})
        </footer>
      </main>
      <LoginDialog />
    </div>
  );
}

export default function App() {
  return (
    <LanguageProvider>
      <ToastProvider>
        <BackendProvider>
          <Shell />
        </BackendProvider>
      </ToastProvider>
    </LanguageProvider>
  );
}
