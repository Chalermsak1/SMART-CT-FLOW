import { lazy, useEffect, useState } from 'react';
import { BackendLive } from './components/backend/BackendLive';
import { BackendProvider } from './components/backend/BackendProvider';
import { ConnectionStatus } from './components/backend/ConnectionStatus';
import { LoginDialog } from './components/backend/LoginDialog';
import { LiveOrchestrator } from './components/dashboard/LiveOrchestrator';
import { Header } from './components/layout/Header';
import type { TabId } from './components/layout/Header';
import { TabPanel } from './components/layout/TabPanel';
import { ToastProvider } from './components/layout/Toasts';
import { useBackend } from './hooks/useBackend';
import { LIVE_SPEEDS, useDigitalTwin, useLiveOrchestrator } from './hooks/useSimulation';
import { BACKEND_SPEEDS, useSimMinute } from './lib/backendView';

// The Twin (charts) and Predictor views are code-split: their code loads on first visit, not with the Live view.
const DigitalTwin = lazy(() => import('./components/simulator/DigitalTwin').then((m) => ({ default: m.DigitalTwin })));
const AIPredictor = lazy(() => import('./components/analytics/AIPredictor').then((m) => ({ default: m.AIPredictor })));

function Shell() {
  const [tab, setTab] = useState<TabId>('live');
  const be = useBackend();
  const server = be.mode === 'backend';
  // Both simulations live at the app root so state survives tab switches. The in-browser
  // simulation is the offline demo; it is paused while the server drives the Live view.
  const live = useLiveOrchestrator();
  const twin = useDigitalTwin();
  const { play, pause } = live.clock;
  useEffect(() => {
    if (be.mode === 'demo') play();
    else pause();
  }, [be.mode, play, pause]);
  const serverMinute = useSimMinute(server ? be.snapshot : null, be.receivedAt);
  const snapClock = be.snapshot?.clock;
  const speedLabel = server ? (BACKEND_SPEEDS.find((s) => s.speed === snapClock?.speed)?.label ?? `${snapClock?.speed ?? ''}×`) : (LIVE_SPEEDS.find((s) => s.rate === live.clock.rate)?.label ?? '');

  return (
    <div className="min-h-screen">
      <Header
        tab={tab}
        onTab={setTab}
        liveTime={server && snapClock ? serverMinute : live.clock.time}
        liveRunning={server ? !!snapClock?.running : live.clock.running}
        speedLabel={speedLabel}
        status={<ConnectionStatus />}
      />
      <main className="mx-auto max-w-[1440px] px-5 pb-16 pt-6 lg:px-8">
        <div role="tabpanel" id="panel-live" aria-labelledby="tab-live" hidden={tab !== 'live'}>
          {server ? <BackendLive /> : <LiveOrchestrator live={live} />}
        </div>
        <TabPanel id="twin" active={tab === 'twin'}>
          <DigitalTwin twin={twin} active={tab === 'twin'} />
        </TabPanel>
        <TabPanel id="predictor" active={tab === 'predictor'}>
          <AIPredictor comparison={twin.comparison} insights={twin.insights} seed={twin.config.seed} patients={twin.config.dailyPatients} />
        </TabPanel>
        <footer className="mt-10 border-t border-black/[0.06] pt-5 text-center text-[11.5px] leading-relaxed text-subtle">
          Smart CT Flow · hackathon prototype · all patients, hospitals, routes and timings are synthetic and pseudonymised —{' '}
          {server ? 'served by the Smart CT Flow operations server (simulated clock)' : 'generated in the browser (offline demo)'}. No real GPS, hospital information system or traffic API is connected; FHIR R4 resources come from a mock adapter.
          Clinical priorities and schedule changes require authorised staff approval. Not a clinically validated medical device.
        </footer>
      </main>
      <LoginDialog />
    </div>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <BackendProvider>
        <Shell />
      </BackendProvider>
    </ToastProvider>
  );
}
