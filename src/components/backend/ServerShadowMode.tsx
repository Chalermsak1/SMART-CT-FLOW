import { useBackend } from '../../hooks/useBackend';
import { ShadowModePanel } from './ShadowModePanel';

/** Shadow Mode card, shown only when signed in to the server with read access to operations. */
export function ServerShadowMode() {
  const be = useBackend();
  if (be.mode !== 'backend' || !be.snapshot || !be.can('operations:read')) return null;
  return <ShadowModePanel activeVersion={be.snapshot.schedule.active_version} />;
}
