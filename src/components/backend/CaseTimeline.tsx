import { useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { CaseAuditItem, CaseTimelineItem, CaseView, FactKey } from '../../api/types';
import { useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { messages } from '../../i18n/messages';
import { channelLabel, factLabel, hhmm } from './caseFormat';

const FACT_KEYS = new Set(['prev_contrast_reaction', 'kidney_risk', 'egfr', 'iv_line', 'weight', 'outside_imaging']);

function whatText(t: (k: MessageKey, v?: Record<string, string | number>) => string, item: { what?: string; action?: string; detail: Record<string, unknown> | null }) {
  const action = item.what ?? item.action ?? '';
  const key = `tl.${action}`;
  const base = key in messages ? t(key as MessageKey) : action;
  const fact = item.detail?.key;
  return typeof fact === 'string' && FACT_KEYS.has(fact) ? `${base}: ${factLabel(t, fact as FactKey)}` : base;
}

/** What happened to this patient, in the order it happened: when it happened, when it was entered, by whom, how. */
export function CaseTimeline({ items }: { items: CaseTimelineItem[] }) {
  const { t } = useT();
  const shown = items.filter((i) => i.what !== 'case.view');
  return (
    <section aria-labelledby="case-timeline-title">
      <h3 id="case-timeline-title" className="text-[14px] font-semibold text-ink">
        {t('tl.title')}
      </h3>
      {shown.length === 0 ? (
        <p className="mt-1 text-[12px] text-muted">{t('tl.empty')}</p>
      ) : (
        <ol aria-label={t('tl.title')} className="mt-2 space-y-1.5">
          {shown.map((i, n) => (
            <li key={n} className="rounded-lg bg-canvas px-3 py-1.5">
              <p className="text-[12.5px] font-medium text-ink">{whatText(t, i)}</p>
              <p className="text-[11.5px] text-ink-2">{[hhmm(i.happened_at), t('tl.entered', { at: hhmm(i.recorded_at) }), i.by ?? '—', i.how ? channelLabel(t, i.how) : null].filter(Boolean).join(' · ')}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** Every recorded change to this case (append-only audit), loaded when opened. */
export function CaseAudit({ view }: { view: CaseView }) {
  const { t } = useT();
  const [items, setItems] = useState<CaseAuditItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => {
    if (items) return;
    api.caseAudit(view.kind, view.id).then(
      (r) => setItems(r.items),
      (e) => setErr(e instanceof ApiError ? e.message : String(e)),
    );
  };
  return (
    <details className="rounded-xl ring-1 ring-inset ring-black/[0.06]" onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && load()}>
      <summary className="cursor-pointer px-3 py-2 text-[12.5px] font-semibold text-ink">{t('case.audit')}</summary>
      <div className="px-3 pb-3">
        {err && <p role="alert" className="text-[12px] text-red-700">{err}</p>}
        {items && items.length === 0 && <p className="text-[12px] text-muted">{t('case.auditEmpty')}</p>}
        {items && items.length > 0 && (
          <ol className="space-y-1 text-[11.5px] text-ink-2">
            {items.map((i) => (
              <li key={i.id} className="break-words">
                {[hhmm(i.at), i.user ?? '—', whatText(t, i), i.detail ? JSON.stringify(i.detail) : null].filter(Boolean).join(' · ')}
              </li>
            ))}
          </ol>
        )}
      </div>
    </details>
  );
}
