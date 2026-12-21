import { Printer } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useBackend } from '../../hooks/useBackend';
import { useT } from '../../i18n';
import { DowntimeSheet } from './DowntimeSheet';

const now = () => new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

/** Header button for department staff: prints the last received snapshot, even when the server is unreachable. */
export function DowntimePrint() {
  const be = useBackend();
  const { t } = useT();
  const [printedAt, setPrintedAt] = useState<string | null>(null);
  const snap = be.snapshot;
  useEffect(() => {
    if (!printedAt) return;
    const done = () => setPrintedAt(null);
    window.addEventListener('afterprint', done);
    window.print();
    return () => window.removeEventListener('afterprint', done);
  }, [printedAt]);
  if (be.mode !== 'backend' || !snap || snap.scope === 'referring') return null;
  return (
    <>
      <button
        type="button"
        onClick={() => setPrintedAt(now())}
        title={t('dt.print')}
        aria-label={t('dt.print')}
        className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-black/[0.05] text-ink transition-colors hover:bg-black/[0.08]"
      >
        <Printer className="h-4 w-4" aria-hidden />
      </button>
      {printedAt && (
        <div className="downtime-print hidden print:block">
          <DowntimeSheet snapshot={snap} printedAt={printedAt} />
        </div>
      )}
    </>
  );
}
