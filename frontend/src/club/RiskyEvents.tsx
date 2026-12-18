import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { Event } from '../admin/types';
import { Empty } from '../admin/ui';
import { dayLabel, eventHours, parisDay } from './calendar';
import { useClub } from './context';
import { eventStatus, StatusBadge, useEventLink, useTeamNames } from './events';

/** Même délai que les alertes d’annulation et de conflit (RISK_NOTICE, API). */
const NOTICE_MS = 14 * 86_400_000;

/** Événements en conflit ou annulés des deux prochaines semaines : tous pour un administrateur,
 * ceux de ses équipes ou dont il est référent pour un coach ; rien pour les autres comptes. */
export function RiskyEvents({ events }: { events: Event[] }) {
  const { account, admin, assignments, teams } = useClub();
  const link = useEventLink();
  const teamNames = useTeamNames();
  const [now] = useState(() => Date.now());
  if (!admin && !account.roles.includes('coach')) return null;
  const coached = teams.filter(
    (team) =>
      team.referent_ids.includes(account.id) ||
      assignments.some((item) => item.team_id === team.id && item.kind === 'coach'),
  );
  const mine = (event: Event) =>
    event.referent_ids.includes(account.id) ||
    coached.some((team) =>
      // Sans équipe organisatrice, l’événement concerne toute la section.
      event.team_ids?.length
        ? event.team_ids.includes(team.id)
        : event.section_ids.includes(team.section_id),
    );
  const risky = events.filter(
    (event) =>
      eventStatus(event) &&
      Date.parse(event.ends_at) > now &&
      Date.parse(event.starts_at) <= now + NOTICE_MS &&
      (admin || mine(event)),
  );
  return (
    <section className="admin-card club-risky" aria-labelledby="club-risky-title">
      <h3 id="club-risky-title">Événements à risque</h3>
      <p className="admin-hint">
        {admin ? 'Tout le club' : 'Vos équipes'}, en conflit ou annulés dans les deux prochaines
        semaines.
      </p>
      {!risky.length && <Empty>Aucun événement à risque.</Empty>}
      <ul className="club-plain-list">
        {risky.map((event) => (
          <li key={event.id} className={`club-${eventStatus(event)}`}>
            <Link to={link(event.id)}>{event.title}</Link> <StatusBadge event={event} />
            <span className="admin-hint">
              {' '}
              {[
                `${dayLabel(parisDay(event.starts_at))}, ${eventHours(event)}`,
                teamNames(event.team_ids ?? []).join(', '),
                event.conflict && event.conflict_note,
                event.overbooked && 'Capacité dépassée',
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
