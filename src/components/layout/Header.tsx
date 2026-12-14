import { Activity, BrainCircuit, Layers } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { clockSec, cn } from '../../lib/format';
import { StatusDot, SyntheticTag } from './primitives';

export type TabId = 'live' | 'twin' | 'predictor';

const TABS: { id: TabId; label: string; thai: string; icon: LucideIcon }[] = [
  { id: 'live', label: 'Live Orchestrator', thai: 'หน้าจอควบคุมหน้างาน', icon: Activity },
  { id: 'twin', label: 'Digital Twin', thai: 'จำลอง Before vs. After', icon: Layers },
  { id: 'predictor', label: 'AI Predictor', thai: 'วิเคราะห์คอขวดและทำนายเวลา', icon: BrainCircuit },
];

export function Header({ tab, onTab, liveTime, liveRunning, speedLabel, status }: { tab: TabId; onTab: (t: TabId) => void; liveTime: number; liveRunning: boolean; speedLabel: string; status?: ReactNode }) {
  return (
    <header className="sticky top-0 z-40 border-b border-black/[0.06] bg-white/70 backdrop-blur-xl backdrop-saturate-150">
      <div className="mx-auto flex h-[68px] max-w-[1440px] items-center gap-4 px-5 lg:px-8">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[11px] bg-gradient-to-br from-primary to-teal text-white shadow-[0_6px_16px_-6px_rgba(0,122,255,0.6)]">
            <svg viewBox="0 0 24 24" className="h-5 w-5" aria-hidden>
              <circle cx="12" cy="12" r="7" fill="none" stroke="currentColor" strokeWidth="2" />
              <circle cx="12" cy="12" r="2.4" fill="currentColor" />
              <path d="M12 2.5v3M12 18.5v3" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </span>
          <div className="hidden min-w-0 sm:block">
            <div className="text-[15px] font-semibold leading-tight tracking-[-0.015em] text-ink">Smart CT Flow</div>
            <div className="truncate text-[11.5px] leading-tight text-muted">AI-Powered CT Queue Orchestrator</div>
          </div>
        </div>

        <nav role="tablist" aria-label="Views" className="mx-auto flex rounded-[13px] bg-black/[0.05] p-[3px]">
          {TABS.map((t) => {
            const active = t.id === tab;
            const Icon = t.icon;
            return (
              <button
                key={t.id}
                role="tab"
                type="button"
                id={`tab-${t.id}`}
                aria-selected={active}
                aria-controls={`panel-${t.id}`}
                onClick={() => onTab(t.id)}
                className={cn(
                  'flex items-center gap-2 rounded-[10px] px-3 py-1.5 text-left transition-all duration-200 xl:px-4',
                  active ? 'bg-white shadow-[0_1px_3px_rgba(0,0,0,0.12),0_0_0_0.5px_rgba(0,0,0,0.04)]' : 'hover:bg-white/50',
                )}
              >
                <Icon className={cn('h-4 w-4 shrink-0', active ? 'text-primary' : 'text-muted')} aria-hidden />
                <span className="flex flex-col">
                  <span className={cn('text-[13px] font-semibold leading-tight', active ? 'text-ink' : 'text-ink-2')}>{t.label}</span>
                  <span className="thai hidden text-[10.5px] leading-tight text-muted xl:block">{t.thai}</span>
                </span>
              </button>
            );
          })}
        </nav>

        <div className="flex shrink-0 items-center gap-3">
          <div className="hidden items-center gap-2 rounded-full bg-black/[0.04] px-3 py-1.5 lg:flex" title="Simulated hospital time (independent from your browser clock)">
            <StatusDot tone={liveRunning ? 'success' : 'neutral'} pulse={liveRunning} />
            <span className="num text-[13px] font-semibold text-ink">{clockSec(liveTime)}</span>
            <span className="num text-[11.5px] text-muted">{liveRunning ? speedLabel : 'paused'}</span>
          </div>
          {status}
          <SyntheticTag className="hidden md:inline-flex" />
        </div>
      </div>
    </header>
  );
}
