/**
 * Garde les pages déjà ouvertes sur la dernière version déployée.
 *
 * Les fichiers construits portent leur empreinte dans leur nom (`/assets/index-….js`) et
 * `index.html` n’est jamais mis en cache : s’il cite d’autres fichiers que la page ouverte, une
 * nouvelle version est en ligne et la page se recharge.
 */

/** Intervalle entre deux vérifications, page ouverte. */
export const CHECK_MS = 60_000;
/** Écart minimal entre deux vérifications (retour sur l’onglet, changement de page…). */
const THROTTLE_MS = 5_000;
/** Pas de rechargement au milieu d’un geste. */
export const QUIET_MS = 3_000;
/** Une saisie abandonnée ne retient plus la mise à jour. */
export const ABANDONED_MS = 5 * 60_000;
/** Pas de boucle si le serveur alterne entre deux versions pendant un déploiement. */
export const RELOAD_GAP_MS = 2 * 60_000;
const RELOAD_KEY = 'lsoc_update_reload';

/** Fichiers construits cités par un `index.html`. */
export function publishedAssets(html: string): string[] {
  return [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((match) => match[1]!);
}

/** Fichiers construits de la page ouverte ; aucun avec le serveur de développement. */
export function loadedAssets(): string[] {
  return [...document.querySelectorAll('script[src], link[rel="stylesheet"][href]')]
    .map((element) => element.getAttribute('src') ?? element.getAttribute('href') ?? '')
    .filter((path) => path.startsWith('/assets/'));
}

function reloadedRecently(): boolean {
  try {
    return Date.now() - Number(sessionStorage.getItem(RELOAD_KEY) ?? 0) < RELOAD_GAP_MS;
  } catch {
    // Sans stockage, rien n’arrêterait une boucle : le bouton du bandeau reste disponible.
    return true;
  }
}

type Field = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;

/** Champ dont la saisie serait perdue ; les filtres, hors formulaire, n’en font pas partie. */
function editedField(target: EventTarget | null): Field | null {
  if (target instanceof HTMLTextAreaElement) return target;
  if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement)
    return target.closest('form') ? target : null;
  return null;
}

export interface UpdateWatcher {
  /** Changement de page : moment idéal pour recharger. */
  navigated: () => void;
  stop: () => void;
}

export function watchUpdates({
  loaded,
  reload,
  onStale,
}: {
  loaded: string[];
  reload: () => void;
  onStale: (stale: boolean) => void;
}): UpdateWatcher {
  if (!loaded.length) return { navigated: () => undefined, stop: () => undefined };
  const controller = new AbortController();
  const { signal } = controller;
  const edited = new Set<Field>();
  let lastActivity = 0;
  let lastCheck = 0;
  let stale = false;
  let checking = false;

  /** Saisie, fenêtre ou lien à usage unique (invitation, mot de passe) encore à l’écran. */
  function unsaved(): boolean {
    for (const field of edited) if (!field.isConnected) edited.delete(field);
    return (
      [...edited].some((field) => field.value !== '') ||
      document.querySelector('dialog[open], .invitation-box') !== null
    );
  }
  function ready(navigation: boolean): boolean {
    const idle = Date.now() - lastActivity;
    if (reloadedRecently() || (!navigation && idle < QUIET_MS)) return false;
    return idle >= ABANDONED_MS || !unsaved();
  }
  /** Relit toujours le serveur avant de recharger : hors ligne, la page ouverte reste. */
  async function check(navigation = false) {
    if (checking) return;
    checking = true;
    lastCheck = Date.now();
    try {
      const response = await fetch('/index.html', { cache: 'no-store', signal });
      const published = response.ok ? publishedAssets(await response.text()) : [];
      // Réponse d’un proxy ou page de maintenance : rien à comparer.
      if (signal.aborted || !published.length) return;
      const next = published.some((path) => !loaded.includes(path));
      if (next !== stale) onStale(next);
      stale = next;
      if (!stale || !ready(navigation)) return;
      sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
      reload();
    } catch {
      // Réseau coupé ou serveur en redémarrage : prochaine vérification.
    } finally {
      checking = false;
    }
  }
  const checkSoon = () => {
    if (document.visibilityState === 'visible' && Date.now() - lastCheck >= THROTTLE_MS)
      void check();
  };
  const active = () => {
    lastActivity = Date.now();
  };

  for (const type of ['pointerdown', 'keydown', 'wheel', 'touchmove'])
    document.addEventListener(type, active, { capture: true, passive: true, signal });
  for (const type of ['input', 'change'])
    document.addEventListener(
      type,
      (event) => {
        active();
        const field = editedField(event.target);
        if (field) edited.add(field);
      },
      { capture: true, signal },
    );
  document.addEventListener('visibilitychange', checkSoon, { signal });
  for (const type of ['focus', 'online', 'pageshow'])
    window.addEventListener(type, checkSoon, { signal });
  const timer = window.setInterval(() => {
    const due = Date.now() - lastCheck >= CHECK_MS;
    // Version dépassée : on guette le premier moment calme.
    if (due || (stale && Date.now() - lastCheck >= THROTTLE_MS && ready(false))) void check();
  }, 1_000);
  void check();

  return {
    navigated: () => {
      if (stale || Date.now() - lastCheck >= THROTTLE_MS) void check(true);
    },
    stop: () => {
      controller.abort();
      window.clearInterval(timer);
    },
  };
}
