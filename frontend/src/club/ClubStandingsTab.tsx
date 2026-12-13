import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useLoad } from '../admin/data';
import { Badge, Empty, LoadState } from '../admin/ui';
import { dayLabel, parisDay, timeLabel } from './calendar';
import { useClub } from './context';

interface Standing {
  rank: number;
  team: string;
  points: number;
  played: number;
  won: number;
  lost: number;
  forfeits: number;
  wins_3_0: number;
  wins_3_1: number;
  wins_3_2: number;
  losses_2_3: number;
  losses_1_3: number;
  losses_0_3: number;
}
interface TeamMatch {
  match_code: string;
  kickoff_at: string;
  home_team: string;
  away_team: string;
  /** Absent d’un match joué avant le premier import : la FFVB n’en affiche plus que le score. */
  location: string | null;
  /** Journée connue, heure à compléter ; absent d’une API antérieure. */
  time_unknown?: boolean;
  score: {
    home_sets: number;
    away_sets: number;
    /** Points de l’équipe à domicile en premier : « 25:21 ». */
    set_scores: string[];
    points: string;
  } | null;
}
export interface TeamStandings {
  source_id: string;
  season: string;
  pool: string;
  /** Intitulé FFVB de la compétition ; absent tant que le classement n’a pas été relevé. */
  title: string | null;
  /** Nom de l’équipe du club sur la FFVB. */
  club_team: string;
  team_id: string;
  team_name: string;
  section_id: string;
  section_name: string;
  /** Dernier relevé du classement, une fois par jour et le soir des matchs. */
  updated_at: string | null;
  rows: Standing[];
  /** Matchs de l’équipe sur la saison, du plus ancien au plus récent. */
  matches: TeamMatch[];
  /** Page FFVB de la poule d’où proviennent le classement et les matchs : tous ses matchs. */
  source_url: string;
}

// Même comparaison que le backend : sans accents, sans casse, espaces réduits.
const normalize = (value: string) =>
  value.normalize('NFKD').replace(/\p{M}/gu, '').toUpperCase().replace(/\s+/g, ' ').trim();

// Colonnes après le rang et l’équipe : intitulé affiché, intitulé lu et valeur.
const columns: { label: string; title: string; value: (row: Standing) => number }[] = [
  { label: 'Pts', title: 'Points', value: (row) => row.points },
  { label: 'J', title: 'Matchs joués', value: (row) => row.played },
  { label: 'G', title: 'Matchs gagnés', value: (row) => row.won },
  { label: 'P', title: 'Matchs perdus', value: (row) => row.lost },
  { label: '3-0', title: 'Victoires 3-0', value: (row) => row.wins_3_0 },
  { label: '3-1', title: 'Victoires 3-1', value: (row) => row.wins_3_1 },
  { label: '3-2', title: 'Victoires 3-2', value: (row) => row.wins_3_2 },
  { label: '2-3', title: 'Défaites 2-3', value: (row) => row.losses_2_3 },
  { label: '1-3', title: 'Défaites 1-3', value: (row) => row.losses_1_3 },
  { label: '0-3', title: 'Défaites 0-3', value: (row) => row.losses_0_3 },
];

/** Classement d’une équipe : la poule entière, l’équipe du club mise en avant. */
function StandingsTable({ item }: { item: TeamStandings }) {
  if (!item.rows.length) return <p className="club-day-empty">Classement pas encore disponible.</p>;
  const club = normalize(item.club_team);
  return (
    <>
      <p className="admin-hint">
        {item.title ?? item.pool} · saison {item.season}
        {item.updated_at &&
          ` · mis à jour le ${dayLabel(parisDay(item.updated_at))} à ${timeLabel(item.updated_at)}`}
      </p>
      <div className="club-standings-scroll">
        <table className="club-standings">
          <caption className="visually-hidden">Classement {item.team_name}</caption>
          <thead>
            <tr>
              <th scope="col">
                <abbr title="Rang">#</abbr>
              </th>
              <th scope="col">Équipe</th>
              {columns.map((column) => (
                <th key={column.label} scope="col">
                  <abbr title={column.title}>{column.label}</abbr>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {item.rows.map((row) => {
              const own = normalize(row.team) === club;
              return (
                <tr
                  key={`${row.rank}:${row.team}`}
                  className={own ? 'club-standings-own' : undefined}
                  aria-current={own ? 'true' : undefined}
                >
                  <td>{row.rank}</td>
                  <th scope="row">{row.team}</th>
                  {columns.map((column) => (
                    <td key={column.label}>{column.value(row) || '–'}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}

/** Un match : date et heure, équipes et score, puis lieu et détail des sets. */
function MatchRow({ match, club }: { match: TeamMatch; club: string }) {
  const home = normalize(match.home_team) === club;
  const score = match.score;
  const won =
    score && (home ? score.home_sets > score.away_sets : score.away_sets > score.home_sets);
  const details = [
    match.location && `Lieu : ${match.location}`,
    score && `Sets : ${score.set_scores.join(' · ')}`,
    score?.points && `points ${score.points.replace('-', ' – ')}`,
  ].filter(Boolean);
  return (
    <li className="club-result">
      <span className="club-result-date">
        {dayLabel(parisDay(match.kickoff_at))} ·{' '}
        {match.time_unknown ? 'heure à compléter' : timeLabel(match.kickoff_at)}
      </span>
      <span className="club-result-teams">
        <span className={home ? 'club-result-club' : undefined}>{match.home_team}</span>{' '}
        <span aria-hidden="true">/</span>{' '}
        <span className={home ? undefined : 'club-result-club'}>{match.away_team}</span>
      </span>
      {score ? (
        <>
          <Badge tone={won ? 'good' : 'danger'}>{won ? 'Victoire' : 'Défaite'}</Badge>
          {/* Le score suit la pastille, l’équipe à domicile en premier. */}
          <strong aria-label={`${score.home_sets} sets à ${score.away_sets}`}>
            {score.home_sets} – {score.away_sets}
          </strong>
        </>
      ) : (
        <Badge>{home ? 'Domicile' : 'Extérieur'}</Badge>
      )}
      {details.length > 0 && <span className="club-result-sets">{details.join(' · ')}</span>}
    </li>
  );
}

/** Matchs de l’équipe sous son classement, en deux onglets : à venir (le plus proche d’abord),
 * ouvert par défaut, et joués (le plus récent d’abord). Un match passé sans score attend son
 * résultat parmi les matchs à venir. */
function TeamMatches({ item }: { item: TeamStandings }) {
  const club = normalize(item.club_team);
  const [tab, setTab] = useState<'upcoming' | 'played'>('upcoming');
  const id = useId();
  const groups = {
    upcoming: {
      title: 'Matchs à venir',
      matches: item.matches.filter((match) => !match.score),
      empty: 'Aucun match à venir.',
    },
    played: {
      title: 'Matchs joués',
      matches: item.matches.filter((match) => match.score).reverse(),
      empty: 'Aucun match joué pour le moment.',
    },
  };
  const current = groups[tab];
  return (
    <div className="club-team-matches">
      <div className="club-matches-tabs" role="tablist" aria-label={`Matchs de ${item.team_name}`}>
        {(Object.keys(groups) as (keyof typeof groups)[]).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            id={`${id}-${key}`}
            aria-selected={tab === key}
            aria-controls={`${id}-panel`}
            className={tab === key ? 'active' : undefined}
            onClick={() => setTab(key)}
          >
            {groups[key].title}{' '}
            <span className="club-matches-count">{groups[key].matches.length}</span>
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${id}-panel`} aria-label={`${current.title} · ${item.team_name}`}>
        {current.matches.length ? (
          <ul className="club-plain-list club-results-list">
            {current.matches.map((match) => (
              <MatchRow key={match.match_code} match={match} club={club} />
            ))}
          </ul>
        ) : (
          <p className="club-day-empty">{current.empty}</p>
        )}
      </div>
    </div>
  );
}

/** Une compétition d’une équipe : lien vers la FFVB, classement puis matchs. `focused` :
 * équipe demandée par l’adresse, la page défile jusqu’à elle. `several` : l’équipe dispute
 * plusieurs compétitions, chacune nommée dans son titre. */
function TeamStandingsCard({
  item,
  focused,
  several,
}: {
  item: TeamStandings;
  focused: boolean;
  several: boolean;
}) {
  const element = useRef<HTMLElement>(null);
  useEffect(() => {
    // Absent de certains environnements (tests).
    if (focused) element.current?.scrollIntoView?.({ block: 'start' });
  }, [focused]);
  const titleId = `club-standings-${item.source_id}`;
  const name = several ? `${item.team_name} · ${item.title ?? item.pool}` : item.team_name;
  return (
    <section ref={element} className="admin-card club-standings-section" aria-labelledby={titleId}>
      <div className="club-standings-team">
        <h4 id={titleId}>{name}</h4>
        <a
          className="admin-button"
          href={item.source_url}
          target="_blank"
          rel="noreferrer"
          aria-label={`Voir sur la FFVB : ${name} (nouvel onglet)`}
        >
          Voir sur la FFVB
        </a>
      </div>
      <StandingsTable item={item} />
      <TeamMatches item={item} />
    </section>
  );
}

/** Onglet « Résultats des équipes » de Notre club : classement FFVB des équipes dotées d’une
 * source, une section à la fois. `?section=` choisit la section (la première sinon) ;
 * `?equipe=` ouvre la section de l’équipe et fait défiler la page jusqu’à elle.
 */
export function ClubStandingsTab() {
  const { api, guest } = useClub();
  const [search] = useSearchParams();
  const loader = useCallback(
    (signal: AbortSignal) =>
      api.list<TeamStandings>(`${guest ? '/public' : ''}/ffvb/standings`, false, signal),
    [api, guest],
  );
  const result = useLoad(loader);
  const items = result.data ?? [];
  // Sections dans l’ordre alphabétique, équipes de chacune aussi.
  const sections = [...new Map(items.map((item) => [item.section_id, item.section_name]))]
    .sort((left, right) => left[1].localeCompare(right[1], 'fr'))
    .map(([id, name]) => ({
      id,
      name,
      teams: items
        .filter((item) => item.section_id === id)
        .sort((left, right) => left.team_name.localeCompare(right.team_name, 'fr')),
    }));
  // Section affichée : celle de l’équipe demandée, sinon celle de l’adresse, sinon la première.
  const team = search.get('equipe');
  const wanted = items.find((item) => item.team_id === team)?.section_id ?? search.get('section');
  const current = sections.find((section) => section.id === wanted) ?? sections[0];
  function sectionLink(id: string) {
    const next = new URLSearchParams(search);
    next.set('section', id);
    next.delete('equipe');
    return `?${next.toString()}`;
  }
  return (
    <>
      <LoadState result={result} />
      {result.loaded && !result.error && !sections.length && (
        <Empty>Aucune équipe n’a encore de classement FFVB.</Empty>
      )}
      {sections.length > 1 && (
        <nav className="club-page-team-switch" aria-label="Sections">
          {sections.map((section) => (
            <Link
              key={section.id}
              to={sectionLink(section.id)}
              replace
              className={section === current ? 'active' : undefined}
              aria-current={section === current ? 'page' : undefined}
            >
              {section.name}
            </Link>
          ))}
        </nav>
      )}
      {current && (
        <section className="club-standings-list" aria-labelledby="club-standings-title">
          <h3 id="club-standings-title">{current.name}</h3>
          {current.teams.map((item, index) => (
            <TeamStandingsCard
              key={item.source_id}
              item={item}
              // Plusieurs compétitions : la page défile jusqu’à la première.
              focused={
                item.team_id === team &&
                current.teams.findIndex((other) => other.team_id === team) === index
              }
              several={current.teams.filter((other) => other.team_id === item.team_id).length > 1}
            />
          ))}
        </section>
      )}
    </>
  );
}
