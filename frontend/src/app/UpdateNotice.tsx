import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { loadedAssets, watchUpdates, type UpdateWatcher } from './updates';

const reloadPage = () => window.location.reload();

/** Recharge la page ouverte dès qu’une nouvelle version est en ligne ; un bandeau le propose
 * tant qu’une saisie en cours retient le rechargement. */
export function UpdateNotice({ reload = reloadPage }: { reload?: () => void }) {
  const [stale, setStale] = useState(false);
  const watcher = useRef<UpdateWatcher | null>(null);
  const { pathname } = useLocation();
  useEffect(() => {
    const current = watchUpdates({ loaded: loadedAssets(), reload, onStale: setStale });
    watcher.current = current;
    return () => current.stop();
  }, [reload]);
  useEffect(() => watcher.current?.navigated(), [pathname]);
  if (!stale) return null;
  return (
    <div className="update-notice" role="status">
      <span>Une nouvelle version est disponible.</span>
      <button type="button" onClick={reload}>
        Mettre à jour
      </button>
    </div>
  );
}
