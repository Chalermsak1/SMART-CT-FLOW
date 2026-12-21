import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { ApiError, api } from '../../api/client';
import type { CaseView } from '../../api/types';
import { useT } from '../../i18n';
import { Modal } from '../layout/primitives';
import { CaseContext, type CaseKind } from './caseContext';
import { clockOf, protocolName } from './caseFormat';
import { CaseAudit, CaseTimeline } from './CaseTimeline';
import { ReadinessCard } from './ReadinessCard';

/** One patient's case: who and what, the readiness card, what happened, and the full change history. */
function CaseDialog({ kind, id, onClose }: { kind: CaseKind; id: number; onClose: () => void }) {
  const { t } = useT();
  const [view, setView] = useState<CaseView | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    api.caseView(kind, id).then(
      (v) => !cancelled && setView(v),
      (e) => !cancelled && setErr(e instanceof ApiError ? e.message : String(e)),
    );
    return () => {
      cancelled = true;
    };
  }, [kind, id]);

  const header = view
    ? [
        view.pseudo_id,
        protocolName(view.protocol),
        view.contrast == null ? null : t(view.contrast ? 'case.contrast' : 'case.noContrast'),
        view.from ? t('case.from', { from: view.from }) : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : null;
  const when = view
    ? [
        view.arrived != null
          ? t('case.arrivedAt', { time: clockOf(view.arrived) })
          : view.eta != null
            ? t('case.eta', { time: clockOf(view.eta), source: t(view.eta_source === 'staff' ? 'case.etaStaff' : 'case.etaEst') })
            : null,
        view.accepting_physician ? t('case.acceptedBy', { name: view.accepting_physician }) : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : null;

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={
        <div>
          <h2 className="text-[16px] font-semibold text-ink">{t('case.title', { code: view?.code ?? '…' })}</h2>
          {header && <p className="text-[12.5px] text-ink-2">{header}</p>}
          {when && <p className="text-[12px] text-muted">{when}</p>}
        </div>
      }
    >
      {err && (
        <p role="alert" className="text-[12.5px] font-medium text-red-700">
          {t('case.loadFailed', { error: err })}
        </p>
      )}
      {!view && !err && <p className="text-[12.5px] text-muted">{t('case.loading')}</p>}
      {view && (
        <div className="space-y-5">
          <ReadinessCard view={view} onView={setView} />
          <CaseTimeline items={view.timeline} />
          <CaseAudit key={view.timeline.length} view={view} />
        </div>
      )}
    </Modal>
  );
}

export function CaseProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<{ kind: CaseKind; id: number } | null>(null);
  const openCase = useCallback((kind: CaseKind, id: number) => setTarget({ kind, id }), []);
  const value = useMemo(() => ({ openCase }), [openCase]);
  return (
    <CaseContext.Provider value={value}>
      {children}
      {target && <CaseDialog key={`${target.kind}:${target.id}`} kind={target.kind} id={target.id} onClose={() => setTarget(null)} />}
    </CaseContext.Provider>
  );
}
