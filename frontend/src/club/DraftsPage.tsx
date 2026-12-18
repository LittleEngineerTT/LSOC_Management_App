import { useCallback, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { AdminError } from '../admin/api';
import { useLoad } from '../admin/data';
import { dateLabel } from '../admin/time';
import { Badge, Confirm, Empty, EntityForm, LoadState, Notice, str } from '../admin/ui';
import { dayLabel, mondayOf } from './calendar';
import { DraftClub, useClub, type DraftInfo } from './context';
import { PlanningPage } from './PlanningPage';

interface Draft extends DraftInfo {
  created_at: string;
  creator_name: string | null;
  /** Événements touchés, et ceux modifiés depuis dans le vrai planning. */
  changes: number;
  stale: number;
  merged_at: string | null;
  merged_by_name: string | null;
  merge_summary: { event_id: string; title: string; action: Action; fields?: string[] }[] | null;
}
type Action = 'create' | 'update' | 'delete';
interface Change {
  id: string;
  action: Action;
  event_id: string | null;
  title: string;
  starts_at: string | null;
  fields: string[];
  stale: boolean;
}
interface Problem {
  event_id: string | null;
  title: string;
  message: string;
}

const actionLabels: Record<Action, string> = {
  create: 'Création',
  update: 'Modification',
  delete: 'Suppression',
};
const period = (draft: DraftInfo) =>
  `du ${dayLabel(draft.starts_on)} au ${dayLabel(draft.ends_on)}`;

/** Onglet « Brouillons » du planning, réservé aux administrateurs : des plannings alternatifs
 * sur une période, remaniés sans toucher au vrai planning ni prévenir personne, puis fusionnés
 * en une fois. `?brouillon=` ouvre l’un d’eux dans l’écran du planning. */
export function DraftsPage() {
  const { api } = useClub();
  const [search, setSearch] = useSearchParams();
  const opened = search.get('brouillon');
  const [creating, setCreating] = useState(false);
  const [removing, setRemoving] = useState<Draft | null>(null);
  const loader = useCallback(
    (signal: AbortSignal) => api.list<Draft>('/drafts', false, signal),
    [api],
  );
  const result = useLoad(loader);
  function open(draft: DraftInfo | null) {
    setSearch((previous) => {
      const next = new URLSearchParams(previous);
      for (const name of ['event', 'jour']) next.delete(name);
      if (draft) {
        next.set('brouillon', draft.id);
        next.set('semaine', mondayOf(draft.starts_on));
      } else next.delete('brouillon');
      return next;
    });
  }
  if (opened)
    return (
      <OpenDraft
        id={opened}
        onClose={() => {
          open(null);
          result.reload();
        }}
      />
    );
  const drafts = result.data ?? [];
  return (
    <section className="club-drafts" aria-labelledby="drafts-title">
      <div className="club-page-heading">
        <h2 id="drafts-title">Brouillons de planning</h2>
        <button type="button" className="admin-button primary" onClick={() => setCreating(true)}>
          Nouveau brouillon
        </button>
      </div>
      <p className="admin-hint">
        Remaniez le planning d’une période sans toucher au vrai planning : aucune notification ni
        aucun e-mail n’est envoyé. Une fois prêt, le brouillon se fusionne en une fois, et chaque
        personne concernée n’est prévenue qu’une seule fois par événement.
      </p>
      {creating && (
        <EntityForm
          title="Nouveau brouillon"
          fields={[
            { name: 'title', label: 'Titre', required: true, maxLength: 200 },
            { name: 'starts_on', label: 'Du', type: 'date', required: true },
            { name: 'ends_on', label: 'Au', type: 'date', required: true },
          ]}
          initial={{ title: '', starts_on: '', ends_on: '' }}
          submit="Créer et ouvrir"
          onCancel={() => setCreating(false)}
          onSave={async (values, signal) => {
            const created = await api.request<Draft>(
              '/drafts',
              'POST',
              {
                title: str(values, 'title'),
                starts_on: str(values, 'starts_on'),
                ends_on: str(values, 'ends_on'),
              },
              signal,
            );
            setCreating(false);
            open(created);
          }}
        />
      )}
      <LoadState result={result} />
      {result.loaded && !drafts.length && <Empty>Aucun brouillon pour le moment.</Empty>}
      <div className="admin-list">
        {drafts.map((draft) => (
          <article className="admin-row" key={draft.id}>
            <div className="admin-row-copy">
              <h3>{draft.title}</h3>
              <p>
                {period(draft)}
                {draft.creator_name && ` · créé par ${draft.creator_name}`}
              </p>
              {draft.merged_at ? (
                <Badge tone="good">
                  Fusionné le {dateLabel(draft.merged_at)}
                  {draft.merged_by_name && ` par ${draft.merged_by_name}`}
                </Badge>
              ) : (
                <p>
                  {draft.changes
                    ? `${draft.changes} événement${draft.changes > 1 ? 's' : ''} modifié${draft.changes > 1 ? 's' : ''}`
                    : 'Aucune modification'}
                  {draft.stale > 0 && (
                    <>
                      {' · '}
                      <Badge tone="warning">{draft.stale} à revoir</Badge>
                    </>
                  )}
                </p>
              )}
            </div>
            <div className="admin-actions">
              <button type="button" className="admin-button" onClick={() => open(draft)}>
                {draft.merged_at ? 'Consulter' : 'Ouvrir'}
              </button>
              <button
                type="button"
                className="admin-button danger"
                onClick={() => setRemoving(draft)}
              >
                Supprimer
              </button>
            </div>
          </article>
        ))}
      </div>
      {removing && (
        <Confirm
          title={`Supprimer le brouillon « ${removing.title} » ?`}
          label="Supprimer le brouillon"
          onClose={() => setRemoving(null)}
          onConfirm={async (signal) => {
            await api.request(`/drafts/${removing.id}`, 'DELETE', undefined, signal);
            setRemoving(null);
            result.reload();
          }}
        >
          <p>
            {removing.merged_at
              ? 'Le brouillon fusionné disparaît de la liste ; le planning n’est pas modifié.'
              : 'Ses modifications sont abandonnées ; le vrai planning n’est pas modifié.'}
          </p>
        </Confirm>
      )}
    </section>
  );
}

/** Un brouillon ouvert : son bandeau, puis le planning tel qu’il le voit. */
function OpenDraft({ id, onClose }: { id: string; onClose: () => void }) {
  const { api } = useClub();
  const loader = useCallback(
    (signal: AbortSignal) => api.request<Draft>(`/drafts/${id}`, 'GET', undefined, signal),
    [api, id],
  );
  const result = useLoad(loader);
  const [merging, setMerging] = useState(false);
  const [merged, setMerged] = useState('');
  const draft = result.data;
  if (!draft) return <LoadState result={result} />;
  return (
    <>
      <section className="admin-notice club-draft-banner" aria-label="Brouillon ouvert">
        <div>
          <strong>Brouillon : {draft.title}</strong> · {period(draft)}
          <span className="admin-hint">
            {' · '}
            {draft.merged_at
              ? `fusionné le ${dateLabel(draft.merged_at)}${draft.merged_by_name ? ` par ${draft.merged_by_name}` : ''}`
              : `${draft.changes} événement${draft.changes > 1 ? 's' : ''} modifié${draft.changes > 1 ? 's' : ''}${draft.stale ? ` · ${draft.stale} à revoir` : ''}`}
          </span>
        </div>
        <div className="admin-actions">
          {!draft.merged_at && (
            <button
              type="button"
              className="admin-button primary"
              disabled={!draft.changes}
              onClick={() => setMerging(true)}
            >
              Fusionner dans le planning
            </button>
          )}
          <button type="button" className="admin-button" onClick={onClose}>
            Fermer le brouillon
          </button>
        </div>
      </section>
      {merged && <Notice>{merged}</Notice>}
      {draft.merged_at ? (
        <MergeSummary draft={draft} />
      ) : (
        <DraftClub draft={draft} onChange={result.refresh}>
          <PlanningPage />
        </DraftClub>
      )}
      {merging && (
        <MergeDialog
          draft={draft}
          onClose={() => setMerging(false)}
          onMerged={(count) => {
            setMerging(false);
            setMerged(
              `Brouillon fusionné : ${count} événement${count > 1 ? 's' : ''} mis à jour dans le planning.`,
            );
            result.reload();
          }}
        />
      )}
    </>
  );
}

function MergeSummary({ draft }: { draft: Draft }) {
  const items = draft.merge_summary ?? [];
  return (
    <section className="admin-card" aria-labelledby="draft-summary-title">
      <h3 id="draft-summary-title">Appliqué au planning</h3>
      {!items.length && <Empty>Aucun changement appliqué.</Empty>}
      <ul className="club-plain-list">
        {items.map((item) => (
          <li key={`${item.action}:${item.event_id}`}>
            <Badge>{actionLabels[item.action]}</Badge> {item.title}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Fusion : ce qui sera appliqué, les événements à revoir, et le forçage des dépassements. */
function MergeDialog({
  draft,
  onClose,
  onMerged,
}: {
  draft: Draft;
  onClose: () => void;
  onMerged: (count: number) => void;
}) {
  const { api } = useClub();
  const loader = useCallback(
    (signal: AbortSignal) => api.list<Change>(`/drafts/${draft.id}/changes`, false, signal),
    [api, draft.id],
  );
  const changes = useLoad(loader);
  const [force, setForce] = useState(false);
  const [problems, setProblems] = useState<Problem[]>([]);
  return (
    <Confirm
      title={`Fusionner « ${draft.title} » dans le planning ?`}
      label="Fusionner"
      onClose={onClose}
      onConfirm={async (signal) => {
        setProblems([]);
        try {
          const result = await api.request<Draft>(
            `/drafts/${draft.id}/merge`,
            'POST',
            { force },
            signal,
          );
          onMerged(result.merge_summary?.length ?? 0);
        } catch (error) {
          const detail = error instanceof AdminError ? error.detail : null;
          if (detail && typeof detail === 'object' && 'problems' in detail)
            setProblems((detail as { problems: Problem[] }).problems);
          throw error;
        }
      }}
    >
      <p>
        Chaque événement est appliqué une seule fois : les personnes concernées reçoivent une
        notification par événement, quel que soit le nombre de retouches. La fusion se fait en tout
        ou rien.
      </p>
      <LoadState result={changes} />
      <ul className="club-plain-list" aria-label="Modifications à appliquer">
        {(changes.data ?? []).map((change) => (
          <li key={change.id}>
            <Badge>{actionLabels[change.action]}</Badge> {change.title}
            {change.starts_at && (
              <span className="admin-hint"> · {dateLabel(change.starts_at)}</span>
            )}
            {change.stale && (
              <>
                {' '}
                <Badge tone="warning">Modifié depuis dans le vrai planning</Badge>
              </>
            )}
          </li>
        ))}
      </ul>
      <label className="club-confirm">
        <input
          type="checkbox"
          checked={force}
          onChange={(event) => setForce(event.target.checked)}
        />
        Forcer les dépassements de capacité : les événements concernés seront enregistrés en conflit
      </label>
      {problems.length > 0 && (
        <div className="admin-notice" role="alert">
          <strong>À revoir avant de fusionner</strong>
          <ul>
            {problems.map((problem) => (
              <li key={`${problem.event_id}:${problem.message}`}>
                {problem.title} : {problem.message}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Confirm>
  );
}
