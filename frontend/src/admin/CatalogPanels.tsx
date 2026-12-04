import { useCallback, useState, type ReactNode } from 'react';
import { useAdmin, useLoad, useResource } from './data';
import type { Assignment, Gymnasium, Position, Section, Team } from './types';
import { displayName } from './UsersPanel';
import { TeamSourceWarningPreference } from './SourceWarnings';
import {
  choices,
  referentOptions,
  Confirm,
  Empty,
  EntityForm,
  Notice,
  PanelHeading,
  num,
  str,
  type FormField,
  type FormValues,
} from './ui';

interface CatalogConfig<T extends Section> {
  title: string;
  description: string;
  add: string;
  path: string;
  items: T[];
  fields: FormField[];
  initial: (item: T | null) => FormValues;
  payload: (values: FormValues) => object;
  describe: (item: T) => ReactNode;
}
function CatalogPanel<T extends Section>(config: CatalogConfig<T>) {
  const { api, reloadCatalog, admin } = useAdmin();
  const [editing, setEditing] = useState<T | 'new' | null>(null);
  const [removing, setRemoving] = useState<T | null>(null);
  const [notice, setNotice] = useState('');
  const item = editing && editing !== 'new' ? editing : null;
  return (
    <>
      <PanelHeading
        title={config.title}
        description={admin ? config.description : 'Consultation seule.'}
      >
        {admin && (
          <button
            className="admin-button primary"
            onClick={() => {
              setEditing('new');
              setNotice('');
            }}
          >
            {config.add}
          </button>
        )}
      </PanelHeading>
      {notice && <Notice>{notice}</Notice>}
      {editing && (
        <EntityForm
          key={item?.id ?? 'new'}
          title={item ? `Modifier ${item.name}` : config.add}
          fields={config.fields}
          initial={config.initial(item)}
          submit={item ? 'Enregistrer' : 'Créer'}
          onCancel={() => setEditing(null)}
          onSave={async (values, signal) => {
            await api.request(
              item ? `${config.path}/${item.id}` : config.path,
              item ? 'PUT' : 'POST',
              config.payload(values),
              signal,
            );
            setEditing(null);
            setNotice(item ? 'Modification enregistrée.' : 'Création enregistrée.');
            reloadCatalog();
          }}
        />
      )}
      {!config.items.length ? (
        <Empty>
          {admin ? 'Aucun élément pour le moment. Commencez par une création.' : 'Aucun élément.'}
        </Empty>
      ) : (
        <div className="admin-list">
          {config.items.map((value) => (
            <article className="admin-row" key={value.id}>
              <div className="admin-row-copy">
                <h3>{value.name}</h3>
                {config.describe(value)}
              </div>
              {admin && (
                <div className="admin-actions">
                  <button
                    className="admin-button"
                    aria-label={`Modifier ${value.name}`}
                    onClick={() => {
                      setEditing(value);
                      setNotice('');
                    }}
                  >
                    Modifier
                  </button>
                  <button
                    className="admin-button danger"
                    aria-label={`Supprimer ${value.name}`}
                    onClick={() => setRemoving(value)}
                  >
                    Supprimer
                  </button>
                </div>
              )}
            </article>
          ))}
        </div>
      )}
      {removing && (
        <Confirm
          title={`Supprimer ${removing.name} ?`}
          label="Confirmer la suppression"
          onClose={() => setRemoving(null)}
          onConfirm={async (signal) => {
            await api.request(`${config.path}/${removing.id}`, 'DELETE', undefined, signal);
            if (item?.id === removing.id) setEditing(null);
            setNotice('Suppression effectuée.');
            reloadCatalog();
          }}
        >
          <p>
            Cette suppression est définitive. Si cet élément est encore utilisé, le serveur refusera
            la suppression ; retirez d’abord ses liens.
          </p>
        </Confirm>
      )}
    </>
  );
}
const name: FormField = { name: 'name', label: 'Nom', required: true, maxLength: 120 };
export function GymnasiumsPanel() {
  const { catalog } = useAdmin();
  return (
    <CatalogPanel<Gymnasium>
      title="Gymnases"
      description="Définissez les lieux et le nombre de terrains disponibles pour les réservations."
      add="Ajouter un gymnase"
      path="/gymnasiums"
      items={catalog.gymnasiums}
      fields={[
        name,
        {
          name: 'capacity',
          label: 'Capacité en terrains',
          type: 'number',
          min: 1,
          max: 100,
          required: true,
          hint: 'Une baisse de capacité peut déclencher des alertes sur les réservations existantes.',
        },
      ]}
      initial={(item) => ({ name: item?.name ?? '', capacity: String(item?.capacity ?? 3) })}
      payload={(values) => ({ name: str(values, 'name'), capacity: num(values, 'capacity') })}
      describe={(item) => (
        <p>
          {item.capacity} terrain{item.capacity > 1 ? 's' : ''}
        </p>
      )}
    />
  );
}

export function PositionsPanel() {
  const { catalog } = useAdmin();
  return (
    <CatalogPanel<Position>
      title="Postes des joueurs"
      description="Définissez les postes que l’on peut attribuer aux joueurs dans leurs équipes."
      add="Ajouter un poste"
      path="/positions"
      items={catalog.positions}
      fields={[{ ...name, maxLength: 120 }]}
      initial={(item) => ({ name: item?.name ?? '' })}
      payload={(values) => ({ name: str(values, 'name') })}
      describe={() => null}
    />
  );
}

type Editing =
  | { kind: 'section'; item: Section | null }
  | { kind: 'team'; item: Team | null; section?: string }
  | null;
type Removing = { kind: 'section'; item: Section } | { kind: 'team'; item: Team } | null;

/** Sections dépliables, avec leurs équipes ; un coach les consulte sans les modifier. */
export function SectionsTeamsPanel() {
  const { api, catalog, reloadCatalog, admin, referents } = useAdmin();
  const [editing, setEditing] = useState<Editing>(null);
  const [removing, setRemoving] = useState<Removing>(null);
  // Effectif : joueurs de chaque équipe regroupés par poste, puis par numéro ; les joueurs
  // sans poste en dernier (périmètre du coach filtré par le serveur).
  const assignments = useResource<Assignment>('/assignments', true);
  const roster = (team: Team) => {
    const players = (assignments.data ?? [])
      .filter((item) => item.team_id === team.id && item.kind === 'player')
      .sort((a, b) => (a.number ?? 100) - (b.number ?? 100));
    const known = (player: Assignment) =>
      catalog.positions.some((position) => position.id === player.position_id);
    return [
      ...catalog.positions.map((position) => ({
        id: position.id,
        name: position.name,
        players: players.filter((player) => player.position_id === position.id),
      })),
      { id: '', name: 'Sans poste', players: players.filter((player) => !known(player)) },
    ].filter((group) => group.players.length);
  };
  const playerName = (id: string) => {
    const user = catalog.users.find((item) => item.id === id);
    return user ? displayName(user) : id;
  };
  const rosterOf = (team: Team) =>
    roster(team).length > 0 && (
      <div className="admin-roster" aria-label={`Joueurs de ${team.name}`}>
        {roster(team).map((group) => (
          <div key={group.id}>
            <h5>{group.name}</h5>
            <ul aria-label={`${group.name} de ${team.name}`}>
              {group.players.map((player) => (
                <li key={player.id}>
                  {playerName(player.user_id)}
                  {player.number != null && (
                    <span className="admin-hint"> · n° {player.number}</span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    );
  const [notice, setNotice] = useState('');
  const start = (value: Editing) => {
    setEditing(value);
    setNotice('');
  };
  const referentNames = (team: Team) =>
    team.referent_ids
      .map((id) => catalog.users.find((user) => user.id === id)?.first_name ?? referents[id] ?? id)
      .join(', ') || 'À attribuer';
  const teamFields: FormField[] = [
    name,
    {
      name: 'section_id',
      label: 'Section',
      type: 'select',
      required: true,
      options: catalog.sections.map((section) => ({ value: section.id, label: section.name })),
    },
    {
      name: 'referent_ids',
      label: 'Référents',
      type: 'choices',
      options: referentOptions(
        catalog.users,
        editing?.kind === 'team' ? (editing.item?.referent_ids ?? []) : [],
      ),
      hint: 'Coachs et administrateurs seulement, à égalité de droits sur l’équipe. Un coach rattaché à l’équipe en devient référent. Un référent actif est requis avant d’activer une source FFVB.',
    },
  ];
  // Les sections sans équipe passent en bas, dans l’ordre reçu.
  const sorted = [...catalog.sections].sort(
    (a, b) =>
      Number(!catalog.teams.some((team) => team.section_id === a.id)) -
      Number(!catalog.teams.some((team) => team.section_id === b.id)),
  );
  const path = (kind: 'section' | 'team') => (kind === 'section' ? '/sections' : '/teams');
  // Formulaire d’une section ou d’une équipe : en haut de la liste pour une création ou une
  // section, dans la fiche de l’équipe pour une équipe existante.
  const formFor = (target: NonNullable<Editing>) => (
    <EntityForm
      key={`${target.kind}:${target.item?.id ?? 'new'}:${target.kind === 'team' ? (target.section ?? '') : ''}`}
      title={
        target.item
          ? target.kind === 'team'
            ? 'Informations de l’équipe'
            : `Modifier ${target.item.name}`
          : target.kind === 'section'
            ? 'Ajouter une section'
            : 'Ajouter une équipe'
      }
      fields={target.kind === 'section' ? [name] : teamFields}
      initial={
        target.kind === 'section'
          ? { name: target.item?.name ?? '' }
          : {
              name: target.item?.name ?? '',
              section_id: target.item?.section_id ?? target.section ?? '',
              referent_ids: target.item?.referent_ids ?? [],
            }
      }
      submit={target.item ? 'Enregistrer' : 'Créer'}
      onCancel={() => setEditing(null)}
      onSave={async (values, signal) => {
        const body =
          target.kind === 'section'
            ? { name: str(values, 'name') }
            : {
                name: str(values, 'name'),
                section_id: str(values, 'section_id'),
                referent_ids: choices(values, 'referent_ids'),
              };
        await api.request(
          target.item ? `${path(target.kind)}/${target.item.id}` : path(target.kind),
          target.item ? 'PUT' : 'POST',
          body,
          signal,
        );
        setEditing(null);
        setNotice(target.item ? 'Modification enregistrée.' : 'Création enregistrée.');
        reloadCatalog();
      }}
    />
  );
  return (
    <>
      <PanelHeading
        title="Sections et équipes"
        description={
          admin
            ? 'Organisez les groupes de pratique du club, rattachez-y les équipes et choisissez leur référent par défaut.'
            : 'Consultation seule.'
        }
      >
        {admin && (
          <div className="admin-actions">
            <button
              className="admin-button primary"
              onClick={() => start({ kind: 'section', item: null })}
            >
              Ajouter une section
            </button>
            {catalog.sections.length > 0 && (
              <button className="admin-button" onClick={() => start({ kind: 'team', item: null })}>
                Ajouter une équipe
              </button>
            )}
          </div>
        )}
      </PanelHeading>
      {notice && <Notice>{notice}</Notice>}
      {/* Une équipe existante s’édite dans sa fiche, à la place de sa ligne. */}
      {editing && !(editing.kind === 'team' && editing.item) && formFor(editing)}
      {!catalog.sections.length ? (
        <Empty>
          {admin
            ? 'Aucune section pour le moment. Créez une section avant d’ajouter une équipe.'
            : 'Aucun élément.'}
        </Empty>
      ) : (
        <div className="admin-list">
          {sorted.map((section) => {
            const teams = catalog.teams.filter((team) => team.section_id === section.id);
            const actions = admin && (
              <div className="admin-actions">
                <button
                  className="admin-button"
                  aria-label={`Modifier ${section.name}`}
                  onClick={() => start({ kind: 'section', item: section })}
                >
                  Modifier la section
                </button>
                <button
                  className="admin-button danger"
                  aria-label={`Supprimer ${section.name}`}
                  onClick={() => setRemoving({ kind: 'section', item: section })}
                >
                  Supprimer la section
                </button>
                <button
                  className="admin-button"
                  aria-label={`Ajouter une équipe dans ${section.name}`}
                  onClick={() => start({ kind: 'team', item: null, section: section.id })}
                >
                  Ajouter une équipe
                </button>
              </div>
            );
            // Sans équipe, rien à déplier : une simple ligne, en bas de la liste.
            if (!teams.length)
              return (
                <article className="admin-section empty" key={section.id}>
                  <div className="admin-section-title">
                    <h3>{section.name}</h3>
                    <span className="admin-hint">0 équipe</span>
                  </div>
                  {actions}
                </article>
              );
            return (
              <details className="admin-section" key={section.id}>
                <summary>
                  <h3>{section.name}</h3>
                  <span className="admin-hint">{teams.length} équipe(s)</span>
                </summary>
                {actions}
                {teams.map((team) =>
                  editing?.kind === 'team' && editing.item?.id === team.id ? (
                    <div key={team.id} className="user-row-card">
                      <section
                        className="admin-card user-card team-card"
                        aria-label={`Équipe ${team.name}`}
                      >
                        <header className="user-card-head">
                          <h4>{team.name}</h4>
                          <button
                            type="button"
                            className="admin-button"
                            onClick={() => setEditing(null)}
                          >
                            Fermer
                          </button>
                        </header>
                        {formFor(editing)}
                        {rosterOf(team)}
                      </section>
                    </div>
                  ) : (
                    <article
                      className={`admin-row${admin ? ' user-row' : ''}`}
                      key={team.id}
                      // Un clic sur l’équipe l’ouvre en modification (administrateurs).
                      onClick={(event) => {
                        if (admin && !(event.target as HTMLElement).closest('button, a, label'))
                          start({ kind: 'team', item: team });
                      }}
                    >
                      <div className="admin-row-copy">
                        <h4>
                          {admin ? (
                            <button
                              type="button"
                              className="user-row-open"
                              onClick={() => start({ kind: 'team', item: team })}
                            >
                              {team.name}
                            </button>
                          ) : (
                            team.name
                          )}
                        </h4>
                        <p>Référents : {referentNames(team)}</p>
                        {rosterOf(team)}
                        {admin && team.ffvb_source_warning_ignored && (
                          <TeamSourceWarningPreference team={team} ignored />
                        )}
                      </div>
                      {admin && (
                        <div className="admin-actions">
                          <button
                            className="admin-button danger"
                            aria-label={`Supprimer ${team.name}`}
                            onClick={() => setRemoving({ kind: 'team', item: team })}
                          >
                            Supprimer
                          </button>
                        </div>
                      )}
                    </article>
                  ),
                )}
              </details>
            );
          })}
        </div>
      )}
      {removing && (
        <ConfirmDeletion
          key={`${removing.kind}:${removing.item.id}`}
          kind={removing.kind}
          name={removing.item.name}
          path={`${path(removing.kind)}/${removing.item.id}`}
          onClose={() => setRemoving(null)}
          onDeleted={() => {
            if (editing?.kind === removing.kind && editing.item?.id === removing.item.id)
              setEditing(null);
            setNotice('Suppression effectuée.');
            reloadCatalog();
          }}
        />
      )}
    </>
  );
}

/** Ce que supprime la suppression d’une section ou d’une équipe (GET …/deletion). */
interface Deletion {
  teams: string[];
  events: number;
  matches: number;
  sources: number;
  detached: number;
  assignments: number;
  requests: number;
}

const plural = (count: number, one: string, many: string) => `${count} ${count > 1 ? many : one}`;

/** Confirmation de la suppression d’une section ou d’une équipe : ce qu’elle emporte est lu
 * avant de pouvoir confirmer. */
function ConfirmDeletion({
  kind,
  name,
  path,
  onClose,
  onDeleted,
}: {
  kind: 'section' | 'team';
  name: string;
  path: string;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const { api } = useAdmin();
  const impact = useLoad(
    useCallback(
      (signal: AbortSignal) => api.request<Deletion>(`${path}/deletion`, 'GET', undefined, signal),
      [api, path],
    ),
  );
  return (
    <Confirm
      title={`Supprimer ${name} ?`}
      label="Confirmer la suppression"
      disabled={!impact.loaded || Boolean(impact.error) || !Array.isArray(impact.data?.teams)}
      onClose={onClose}
      onConfirm={async (signal) => {
        await api.request(path, 'DELETE', undefined, signal);
        onDeleted();
      }}
    >
      <DeletionSummary kind={kind} result={impact} />
    </Confirm>
  );
}

/** Détail de la suppression en cascade, à lire avant de confirmer. */
function DeletionSummary({
  kind,
  result,
}: {
  kind: 'section' | 'team';
  result: { data?: Deletion | null; error?: string; loaded: boolean };
}) {
  if (result.error) return <p role="alert">{result.error}</p>;
  const value = result.data;
  if (!result.loaded) return <p>Calcul de ce qui sera supprimé…</p>;
  // Réponse inattendue : on le dit plutôt que de casser la page.
  if (!value || !Array.isArray(value.teams))
    return <p role="alert">Impossible de calculer ce qui sera supprimé. Réessayez.</p>;
  const items = [
    kind === 'section' &&
      (value.teams.length
        ? `${plural(value.teams.length, 'équipe', 'équipes')} : ${value.teams.join(', ')}`
        : 'aucune équipe'),
    plural(value.events, 'événement', 'événements') +
      (value.matches ? ` (dont ${plural(value.matches, 'match FFVB', 'matchs FFVB')})` : '') +
      ', avec leur historique, leurs inscriptions et leurs questions',
    value.sources > 0 && plural(value.sources, 'source FFVB', 'sources FFVB'),
    value.assignments > 0 &&
      plural(value.assignments, 'rattachement de membre', 'rattachements de membres'),
    value.requests > 0 && plural(value.requests, 'demande de coach', 'demandes de coach'),
  ].filter(Boolean);
  return (
    <>
      <p>Cette suppression est définitive et supprime aussi :</p>
      <ul aria-label="Données supprimées">
        {items.map((item) => (
          <li key={String(item)}>{item}</li>
        ))}
      </ul>
      {value.detached > 0 && (
        <p>
          {plural(value.detached, 'événement partagé', 'événements partagés')} avec d’autres
          sections ou équipes {value.detached > 1 ? 'sont conservés' : 'est conservé'}, sans{' '}
          {kind === 'section' ? 'cette section' : 'cette équipe'}.
        </p>
      )}
      <p>Les comptes des membres sont conservés.</p>
    </>
  );
}
