import { Fragment } from 'react';
import { Link } from 'react-router-dom';
import { Badge, Empty, LoadState, PanelHeading, playerDetails } from '../admin/ui';
import { dayLabel, horizonLabel, parisDay, eventHours } from './calendar';
import { PersonNames, useClub } from './context';
import { DetailHost } from './EventDetail';
import { concernsTeam, useEventLink } from './events';
import { useMyEvents } from './myEvents';
import { isReferentOf } from './teamOrder';

const roles = { player: 'Joueur', coach: 'Coach' } as const;

export function MyTeamsPage() {
  const { account, assignments, teams, sections, positions, admin } = useClub();
  const { result, events } = useMyEvents();
  const link = useEventLink();
  // Une carte par équipe, même coach et joueur à la fois : ses rôles, joueur d’abord.
  const linked = [...new Set(assignments.map((assignment) => assignment.team_id))].flatMap(
    (teamId) => {
      const team = teams.find((item) => item.id === teamId);
      const roleList = assignments
        .filter((assignment) => assignment.team_id === teamId)
        .sort((left, right) => (left.kind === right.kind ? 0 : left.kind === 'player' ? -1 : 1));
      return team ? [{ team, roleList }] : [];
    },
  );
  // Les équipes dont je suis référent d’abord, mises en avant.
  const mine = [
    ...linked.filter(({ team }) => isReferentOf(team, account.id)),
    ...linked.filter(({ team }) => !isReferentOf(team, account.id)),
  ];
  return (
    <>
      <PanelHeading
        title="Mes équipes"
        description="Vos équipes, votre rôle dans chacune et les prochains rendez-vous de chaque équipe."
      />
      {!mine.length && (
        <Empty>
          Vous n’êtes rattaché à aucune équipe.{' '}
          {admin ? (
            <Link to="/app/administration?tab=users">Gérer les rattachements</Link>
          ) : (
            'Un administrateur peut vous rattacher à vos équipes.'
          )}
        </Empty>
      )}
      <LoadState result={result} />
      <div className="club-sections">
        {mine.map(({ team, roleList }) => {
          const upcoming = events
            .map((item) => item.event)
            .filter((event) => concernsTeam(event, team))
            .slice(0, 5);
          return (
            <section
              className={`admin-card club-section ${isReferentOf(team, account.id) ? 'team-referent-card' : 'team-other-card'}`}
              key={team.id}
            >
              <h3>
                {team.name}
                {isReferentOf(team, account.id) && (
                  <>
                    {' '}
                    <Badge tone="referent">Référent</Badge>
                  </>
                )}
              </h3>
              <p>
                {roleList.map((assignment) => (
                  <Fragment key={assignment.id}>
                    <Badge>{roles[assignment.kind]}</Badge>{' '}
                  </Fragment>
                ))}
                <span className="admin-hint">
                  {sections.find((item) => item.id === team.section_id)?.name}
                </span>{' '}
                {roleList
                  .filter((assignment) => assignment.kind === 'player')
                  .map((assignment) => playerDetails(assignment, positions))
                  .join(' · ')}
              </p>
              <p className="admin-hint">
                Référents de l’équipe : <PersonNames ids={team.referent_ids} empty="à désigner" />
              </p>
              <h4>Prochains événements</h4>
              {upcoming.length ? (
                <ul className="club-plain-list">
                  {upcoming.map((event) => (
                    <li key={event.id}>
                      <Link to={link(event.id)}>{event.title}</Link> ·{' '}
                      {dayLabel(parisDay(event.starts_at))}, {eventHours(event)}
                    </li>
                  ))}
                </ul>
              ) : (
                result.loaded && (
                  <p className="club-day-empty">Rien de prévu d’ici au {horizonLabel()}.</p>
                )
              )}
              <Link
                className="admin-button"
                to={`/app/planning?equipe=${encodeURIComponent(team.id)}`}
              >
                Planning de l’équipe
              </Link>
            </section>
          );
        })}
      </div>
      <DetailHost onChanged={result.reload} />
    </>
  );
}
