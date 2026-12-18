import { Link, useLocation, useSearchParams } from 'react-router-dom';
import type { Event } from '../admin/types';
import { Badge, Empty } from '../admin/ui';
import { dayLabel, parisDay, eventHours } from './calendar';
import { isFollowed, useClub } from './context';

// Valeur du filtre « Gymnase » pour les événements hors des gymnases du club.
export const AWAY = 'exterieur';
/** À l’extérieur : sans gymnase du club, et pas un match à domicile au gymnase non associé. */
export function isAway(event: Pick<Event, 'gymnasium_id' | 'occupancy_unknown'>) {
  return !event.gymnasium_id && !event.occupancy_unknown;
}

export const kindLabels: Record<Event['kind'], string> = {
  training: 'Entraînement',
  match: 'Match',
  other: 'Autre activité',
};

type Status = Pick<Event, 'cancelled' | 'conflict' | 'overbooked'>;

/** Statut d’un événement : annulé (décision du club), en conflit (gymnase indisponible, sans
 * être annulé) ou prévu. */
export function eventStatus(event: Status): 'cancelled' | 'conflict' | null {
  if (event.cancelled) return 'cancelled';
  // Conflit : gymnase indisponible, ou dépassement de capacité forcé non encore ignoré.
  return event.conflict || event.overbooked ? 'conflict' : null;
}
/** Classe CSS du statut, précédée d’une espace ; vide pour un événement prévu. */
export function statusClass(event: Status) {
  const status = eventStatus(event);
  return status ? ` ${status}` : '';
}
export const statusLabels = { cancelled: 'Annulé', conflict: 'Conflit' } as const;
export function StatusBadge({ event }: { event: Status }) {
  const status = eventStatus(event);
  if (!status) return null;
  return <Badge tone={status === 'cancelled' ? 'danger' : 'warning'}>{statusLabels[status]}</Badge>;
}

export function EventOrigin({ event }: { event: Pick<Event, 'ffvb_match_id'> }) {
  return (
    <span className={`event-origin origin-${event.ffvb_match_id ? 'ffvb' : 'local'}`}>
      {event.ffvb_match_id ? 'FFVB' : 'Local'}
    </span>
  );
}

export function usePlace() {
  const { gymnasiums } = useClub();
  return (event: Pick<Event, 'gymnasium_id' | 'location'>) =>
    event.gymnasium_id
      ? (gymnasiums.find((gym) => gym.id === event.gymnasium_id)?.name ?? 'Gymnase supprimé')
      : event.location || 'Lieu à préciser';
}
export function useSectionNames() {
  const { sections } = useClub();
  return (ids: string[]) =>
    ids.map((id) => sections.find((section) => section.id === id)?.name ?? 'Section supprimée');
}
export function useTeamNames() {
  const { teams } = useClub();
  return (ids: string[]) =>
    ids.map((id) => teams.find((team) => team.id === id)?.name ?? 'Équipe supprimée');
}
export function registrationOpen(
  event: Pick<Event, 'registration_section_ids' | 'registration_team_ids' | 'registration_quotas'>,
) {
  return (
    event.registration_section_ids.length > 0 ||
    (event.registration_team_ids?.length ?? 0) > 0 ||
    (event.registration_quotas?.length ?? 0) > 0
  );
}

/** Places au total : limite de l’ouverture classique et places réservées. */
export function registrationCapacity(
  event: Pick<Event, 'registration_limit' | 'registration_quotas'>,
) {
  return (
    (event.registration_limit ?? 0) +
    (event.registration_quotas ?? []).reduce((total, quota) => total + quota.limit, 0)
  );
}

/** Lien vers le détail d’un événement, ouvert dans la page courante. */
export function useEventLink() {
  const location = useLocation();
  const [search] = useSearchParams();
  // `day` sélectionne au passage le jour du calendrier où l’événement a été choisi.
  return (id: string, day?: string) => {
    const next = new URLSearchParams(search);
    next.set('event', id);
    if (day) next.set('jour', day);
    return `${location.pathname}?${next.toString()}`;
  };
}

function atLimit(event: Event) {
  return event.registration_count >= registrationCapacity(event);
}

export function EventRow({ event }: { event: Event }) {
  const { follows, account, guest } = useClub();
  const place = usePlace();
  const teamNames = useTeamNames();
  const link = useEventLink();
  const teams = teamNames(event.team_ids ?? []);
  return (
    <li
      className={`club-event kind-${event.kind} origin-${event.ffvb_match_id ? 'ffvb' : 'local'}${statusClass(event)}`}
    >
      <Link to={link(event.id)} className="club-event-link">
        <span className="club-event-time">{eventHours(event)}</span>
        <span className="club-event-copy">
          <strong>{event.title}</strong>
          <span>
            {kindLabels[event.kind]} · {place(event)}
            {event.courts > 0 && ` · ${event.courts} terrain${event.courts > 1 ? 's' : ''}`}
          </span>
          {/* Équipes organisatrices, plutôt que les sections. */}
          {teams.length > 0 && <span className="club-event-teams">{teams.join(', ')}</span>}
        </span>
        <span className="club-event-badges">
          <StatusBadge event={event} />
          {!guest && event.occupancy_unknown && <Badge tone="warning">Lieu non associé</Badge>}
          {!guest && event.referent_ids.includes(account.id) && <Badge tone="good">Référent</Badge>}
          {!guest && !event.referent_ids.length && <Badge tone="warning">Sans référent</Badge>}
          {isFollowed(follows, event) && <Badge>Favori</Badge>}
          {registrationOpen(event) && (
            <Badge tone={atLimit(event) ? 'warning' : 'good'}>
              {atLimit(event) ? 'Complet' : 'Ouvert'} · {event.registration_count}/
              {registrationCapacity(event)}
            </Badge>
          )}
        </span>
      </Link>
    </li>
  );
}

export function Agenda({
  events,
  days,
  empty,
}: {
  events: Event[];
  /** Jours à afficher même vides, sinon seuls les jours occupés. */
  days?: string[];
  empty: string;
}) {
  const groups = new Map<string, Event[]>();
  for (const day of days ?? []) groups.set(day, []);
  for (const event of events) {
    const day = parisDay(event.starts_at);
    groups.set(day, [...(groups.get(day) ?? []), event]);
  }
  if (!events.length && !days) return <Empty>{empty}</Empty>;
  const current = parisDay(new Date());
  return (
    <div className="club-agenda">
      {[...groups.entries()]
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([day, items]) => (
          <section key={day} className={`club-day${day === current ? ' today' : ''}`}>
            <h3>
              {dayLabel(day)}
              {day === current && <Badge tone="good">Aujourd’hui</Badge>}
            </h3>
            {items.length ? (
              <ul className="club-events">
                {items.map((event) => (
                  <EventRow key={event.id} event={event} />
                ))}
              </ul>
            ) : (
              <p className="club-day-empty">Aucun événement.</p>
            )}
          </section>
        ))}
      {!events.length && <Empty>{empty}</Empty>}
    </div>
  );
}

/** Événement qui concerne une équipe : il l’organise, ou il n’a aucune équipe organisatrice et
 * relève de sa section (un entraînement de section, par exemple). */
export function concernsTeam(event: Event, team: { id: string; section_id: string }): boolean {
  const organisers = event.team_ids ?? [];
  return organisers.length
    ? organisers.includes(team.id)
    : event.section_ids.includes(team.section_id);
}
