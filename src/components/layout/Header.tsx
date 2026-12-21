import { Activity, BrainCircuit, ChevronDown, Layers } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { useState } from 'react';
import type { ReactNode } from 'react';
import { LanguageSwitch, useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { CLINICAL } from '../../lib/build';
import { clockSec, cn } from '../../lib/format';
import { StatusDot, SyntheticTag } from './primitives';

export type TabId = 'live' | 'twin' | 'predictor';

const ALL_TABS: { id: TabId; label: MessageKey; shortLabel: MessageKey; icon: LucideIcon }[] = [
  { id: 'live', label: 'tab.liveLong', shortLabel: 'tab.live', icon: Activity },
  { id: 'twin', label: 'tab.twin', shortLabel: 'tab.twin', icon: Layers },
  { id: 'predictor', label: 'tab.predictor', shortLabel: 'tab.predictor', icon: BrainCircuit },
];
// The clinical build has only the live view; the Twin and Predictor are analyst/demo screens.
const TABS = CLINICAL ? ALL_TABS.filter((x) => x.id === 'live') : ALL_TABS;

export function Header({
  tab,
  onTab,
  liveTime,
  liveRunning,
  speedLabel,
  status,
  singleView = false,
}: {
  tab: TabId;
  onTab: (t: TabId) => void;
  liveTime: number;
  liveRunning: boolean;
  speedLabel: string;
  status?: ReactNode;
  singleView?: boolean;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const { t } = useT();
  const current = TABS.find((x) => x.id === tab) ?? TABS[0];
  const CurrentIcon = current.icon;

  return (
    <header className="sticky top-0 z-40 border-b border-black/[0.06] bg-white/75 backdrop-blur-xl backdrop-saturate-150">
      <div className="mx-auto flex min-h-[60px] max-w-[1440px] flex-wrap items-center justify-between gap-x-2 gap-y-2 px-3 py-2 sm:px-5 md:h-[68px] md:flex-nowrap md:gap-4 md:py-0 lg:px-8">
        <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[11px] bg-gradient-to-br from-primary to-teal text-white shadow-[0_6px_16px_-6px_rgba(0,122,255,0.6)]">
            <svg viewBox="0 0 24 24" className="h-5 w-5" aria-hidden>
              <circle cx="12" cy="12" r="7" fill="none" stroke="currentColor" strokeWidth="2" />
              <circle cx="12" cy="12" r="2.4" fill="currentColor" />
              <path d="M12 2.5v3M12 18.5v3" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </span>
          <div className={cn('min-w-0', singleView ? 'block' : 'hidden sm:block')}>
            <div className="truncate text-[15px] font-semibold leading-tight tracking-[-0.015em] text-ink">Smart CT Flow</div>
            <div className="hidden truncate text-[11.5px] leading-tight text-muted md:block">{singleView ? t('app.subtitleReferring') : t('app.subtitle')}</div>
          </div>
          {!singleView && (
            <button
              type="button"
              onClick={() => setMenuOpen((o) => !o)}
              aria-expanded={menuOpen}
              aria-controls="header-view-tabs"
              aria-label={t('tab.switch', { view: t(current.label) })}
              className="inline-flex min-w-0 items-center gap-1.5 rounded-[11px] bg-black/[0.05] px-2.5 py-1.5 text-[12.5px] font-semibold text-ink transition-colors hover:bg-black/[0.08] md:hidden"
            >
              <CurrentIcon className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden />
              <span className="truncate">{t(current.shortLabel)}</span>
              <ChevronDown className={cn('h-3.5 w-3.5 shrink-0 text-muted transition-transform', menuOpen && 'rotate-180')} aria-hidden />
            </button>
          )}
        </div>

        <div className="order-2 flex shrink-0 items-center gap-2 md:order-3 md:gap-3">
          <div className="hidden items-center gap-2 rounded-full bg-black/[0.04] px-3 py-1.5 lg:flex" title={t('clock.title')}>
            <StatusDot tone={liveRunning ? 'success' : 'neutral'} pulse={liveRunning} />
            <span className="num text-[13px] font-semibold text-ink">{clockSec(liveTime)}</span>
            <span className="num text-[11.5px] text-muted">{liveRunning ? speedLabel : t('clock.paused')}</span>
          </div>
          <LanguageSwitch />
          {status}
          <span className="hidden md:inline-flex">
            <SyntheticTag />
          </span>
        </div>

        {!singleView && (
          <nav
            id="header-view-tabs"
            role="tablist"
            aria-label={t('tab.views')}
            className={cn(
              'order-3 w-full rounded-[13px] bg-black/[0.05] p-[3px] md:order-2 md:mx-auto md:flex md:w-auto',
              menuOpen ? 'flex flex-col gap-1 sm:flex-row' : 'hidden',
            )}
          >
            {TABS.map((tb) => {
              const active = tb.id === tab;
              const Icon = tb.icon;
              return (
                <button
                  key={tb.id}
                  role="tab"
                  type="button"
                  id={`tab-${tb.id}`}
                  aria-selected={active}
                  aria-controls={`panel-${tb.id}`}
                  onClick={() => {
                    onTab(tb.id);
                    setMenuOpen(false);
                  }}
                  className={cn(
                    'flex items-center gap-2 rounded-[10px] px-3 py-1.5 text-left transition-colors duration-200 xl:px-4',
                    active ? 'bg-white shadow-[0_1px_3px_rgba(0,0,0,0.12),0_0_0_0.5px_rgba(0,0,0,0.04)]' : 'hover:bg-white/50',
                  )}
                >
                  <Icon className={cn('h-4 w-4 shrink-0', active ? 'text-primary' : 'text-muted')} aria-hidden />
                  <span className={cn('text-[13px] font-semibold leading-tight', active ? 'text-ink' : 'text-ink-2')}>{t(tb.label)}</span>
                </button>
              );
            })}
          </nav>
        )}
      </div>
    </header>
  );
}
