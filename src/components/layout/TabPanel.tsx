import { Suspense, useState } from 'react';
import type { ReactNode } from 'react';
import type { TabId } from './Header';

function TabLoading() {
  return (
    <div role="status" className="card flex min-h-[320px] items-center justify-center text-[13px] text-muted">
      Loading view…
    </div>
  );
}

/** A tab panel that mounts its view on first visit (so lazily loaded code is fetched only when needed) and keeps
 * it mounted — hidden — afterwards, so the view's own state survives tab switches. */
export function TabPanel({ id, active, children }: { id: TabId; active: boolean; children: ReactNode }) {
  const [visited, setVisited] = useState(active);
  if (active && !visited) setVisited(true); // adjust state during render (no extra effect pass)
  return (
    <div role="tabpanel" id={`panel-${id}`} aria-labelledby={`tab-${id}`} hidden={!active}>
      {(visited || active) && <Suspense fallback={<TabLoading />}>{children}</Suspense>}
    </div>
  );
}
