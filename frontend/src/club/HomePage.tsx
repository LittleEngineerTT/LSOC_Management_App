import { openConflicts } from '../admin/ConflictsPanel';
import type { Event, EventConflict } from '../admin/types';
import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { useLoad } from '../admin/data';
import { Empty, LoadState } from '../admin/ui';
import { dayLabel, parisDay, eventHours } from './calendar';
import { useClub } from './context';
import { DetailHost } from './EventDetail';
import {
  eventStatus,
  isAway,
  StatusBadge,
  useEventLink,
  useSectionNames,
  useTeamNames,
} from './events';
import { useMyEvents } from './myEvents';
import { ReleaseNotes } from './ReleaseNotes';
import { RecentResults } from './RecentResults';
import { RiskyEvents } from './RiskyEvents';

/** Équipes nommées en tête d’un événement ; les suivantes sont résumées par « … ». */
const MAX_TEAMS = 3;
/** Événements affichés dans « Mes rendez-vous ». */
const MINE = 6;
/** Fenêtre de « Rendez-vous du club » : les 14 prochains jours. */
const CLUB_WINDOW_MS = 14 * 86_400_000;

export function HomePage() {
  const { account, admin } = useClub();
  const { result, events, all } = useMyEvents();
  const [now] = useState(() => Date.now());
  const upcoming = (event: Event) => Date.parse(event.ends_at) > now;
  // Mes rendez-vous : ce qui me concerne hors entraînements, plus mes favoris, quels qu’ils
  // soient. Une séance seulement ouverte n’est pas un rendez-vous tant qu’on n’y est pas inscrit.
  const mine = events
    .filter(
      ({ event, reasons }) =>
        upcoming(event) &&
        (reasons.includes('followed') ||
          (event.kind !== 'training' && reasons.some((reason) => reason !== 'open'))),
    )
    .slice(0, MINE)
    .map((item) => item.event);
  // Rendez-vous du club : matchs à domicile de toutes les sections dans les 14 prochains jours.
  const club = all.filter(
    (event) =>
      event.kind === 'match' &&
      !isAway(event) &&
      upcoming(event) &&
      Date.parse(event.starts_at) < now + CLUB_WINDOW_MS,
  );
  return (
    <>
      <div className="club-welcome">
        <h2>Bonjour {account.first_name}</h2>
        <p>Voici ce qui vous attend au club.</p>
      </div>
      {admin && <AdminSummary />}
      <div className="club-home">
        <EventList
          id="club-mine-title"
          title="Mes rendez-vous"
          hint="Vos matchs et événements, hors entraînements, et vos favoris."
          result={result}
          events={mine}
          empty="Rien de prévu pour vous."
          action={{ to: '/app/planning?mon=1', label: 'Tout mon planning' }}
        />
        <EventList
          id="club-week-title"
          title="Rendez-vous du club"
          hint="Matchs à domicile de toutes les sections dans les 14 prochains jours."
          result={result}
          events={club}
          empty="Aucun match à domicile dans les 14 prochains jours."
          action={{ to: '/app/planning', label: 'Voir le planning' }}
        />
      </div>
      {/* À la une : derniers résultats et événements à risque, côte à côte. */}
      <div className="club-highlights">
        <RecentResults />
        {result.data && <RiskyEvents events={all} />}
      </div>
      <ReleaseNotes />
      <DetailHost onChanged={result.reload} />
    </>
  );
}

function EventList({
  id,
  title,
  hint,
  result,
  events,
  empty,
  action,
}: {
  id: string;
  title: string;
  hint: string;
  result: ReturnType<typeof useMyEvents>['result'];
  events: Event[];
  empty: string;
  action: { to: string; label: string };
}) {
  const link = useEventLink();
  const teamNames = useTeamNames();
  const sectionNames = useSectionNames();
  // Équipes organisatrices, à défaut les sections, par ordre alphabétique : en tête, en gras.
  // Plusieurs équipes organisatrices forment ensemble leur propre groupe.
  const concerned = (event: Event) =>
    (event.team_ids?.length ? teamNames(event.team_ids) : sectionNames(event.section_ids))
      .sort((a, b) => a.localeCompare(b, 'fr'))
      .join(', ');
  // Au-delà de trois équipes, les suivantes sont résumées par « … » (liste complète au survol).
  const shown = (event: Event) => {
    const names = event.team_ids?.length
      ? teamNames(event.team_ids)
      : sectionNames(event.section_ids);
    const sorted = names.sort((a, b) => a.localeCompare(b, 'fr'));
    return sorted.length > MAX_TEAMS
      ? `${sorted.slice(0, MAX_TEAMS).join(', ')}…`
      : sorted.join(', ');
  };
  return (
    <section className="admin-card" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      <p className="admin-hint">{hint}</p>
      <LoadState result={result} />
      {result.loaded && !events.length && <Empty>{empty}</Empty>}
      <ul className="club-plain-list">
        {events.map((event, index) => {
          const team = concerned(event);
          // Événements successifs de la même équipe : groupés sous un seul titre.
          const grouped = index > 0 && concerned(events[index - 1]!) === team;
          const classes = [
            eventStatus(event) && `club-${eventStatus(event)}`,
            grouped && 'club-event-grouped',
          ].filter(Boolean);
          return (
            <li key={event.id} className={classes.length ? classes.join(' ') : undefined}>
              {team &&
                (grouped ? (
                  <span className="visually-hidden">{team} : </span>
                ) : (
                  <strong
                    className="club-event-team"
                    title={shown(event) === team ? undefined : team}
                  >
                    {shown(event) === team ? (
                      team
                    ) : (
                      <>
                        <span aria-hidden="true">{shown(event)}</span>
                        <span className="visually-hidden">{team}</span>
                      </>
                    )}
                  </strong>
                ))}
              <Link to={link(event.id)}>{event.title}</Link> <StatusBadge event={event} />
              <span className="admin-hint">
                {' '}
                {dayLabel(parisDay(event.starts_at))}, {eventHours(event)}
              </span>
            </li>
          );
        })}
      </ul>
      <Link className="admin-button" to={action.to}>
        {action.label}
      </Link>
    </section>
  );
}

function AdminSummary() {
  const { api } = useClub();
  const loader = useCallback(
    async (signal: AbortSignal) => {
      const [requests, conflicts] = await Promise.all([
        api.list<unknown>('/change-requests', true, signal),
        api.list<EventConflict>('/event-conflicts', false, signal),
      ]);
      // Un conflit de gymnase regroupe ses événements : il compte une fois.
      return { requests: requests.length, conflicts: openConflicts(conflicts) };
    },
    [api],
  );
  const result = useLoad(loader);
  if (!result.data) return <LoadState result={result} />;
  return (
    <div className="admin-overview club-summary">
      <Link to="/app/administration?tab=requests">
        <strong>{result.data.requests}</strong> demande{result.data.requests > 1 ? 's' : ''} à
        valider
      </Link>
      <Link to="/app/administration?tab=conflicts">
        <strong>{result.data.conflicts}</strong> conflit{result.data.conflicts > 1 ? 's' : ''} à
        traiter
      </Link>
    </div>
  );
}
