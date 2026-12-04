import type { CSSProperties } from 'react';
import { Link } from 'react-router-dom';
import type { Event } from '../admin/types';
import { Empty } from '../admin/ui';
import { dayLabel, eventHours, kickoffLabel, today } from './calendar';
import {
  CARD_METRICS,
  cardHeight,
  gridHeight,
  gridTop,
  inRange,
  placeSegments,
  rangeHours,
  splitEvents,
  titleLines,
  useGridScale,
  weekRange,
} from './calendarLayout';
import { useSelectedDay, type CalendarMode } from './CalendarNavigation';
import {
  EventRow,
  eventStatus,
  kindLabels,
  statusClass,
  statusLabels,
  useEventLink,
  usePlace,
} from './events';
import './calendar.css';

export function CalendarLegend() {
  return (
    <div className="calendar-legend" aria-label="Légende du calendrier">
      <span>Cliquez sur un événement pour le consulter.</span>
    </div>
  );
}
export function CalendarView({
  events,
  days,
  mode,
  anchor,
  empty,
}: {
  events: Event[];
  days: string[];
  mode: CalendarMode;
  anchor: string;
  empty: string;
}) {
  const segments = splitEvents(events, days);
  return (
    <>
      {!segments.length && <Empty>{empty}</Empty>}
      {mode === 'week' ? (
        <WeekCalendar key={days[0]} days={days} events={events} anchor={anchor} />
      ) : (
        <MonthCalendar key={anchor.slice(0, 7)} days={days} events={events} anchor={anchor} />
      )}
    </>
  );
}

const weekdayFormat = new Intl.DateTimeFormat('fr-FR', { timeZone: 'UTC', weekday: 'short' });
const weekday = (day: string) => weekdayFormat.format(new Date(`${day}T12:00:00Z`));
function WeekCalendar({
  days,
  events,
  anchor,
}: {
  days: string[];
  events: Event[];
  anchor: string;
}) {
  const current = today();
  const { selected, select } = useSelectedDay(days, anchor);
  // Plage horaire de la semaine, la même que celle d’un gymnase (weekRange) : du début le plus
  // tôt à la fin la plus tardive. La partie hors plage d’un événement (nuit après minuit) est
  // masquée, l’événement reste dans la liste du jour.
  const all = splitEvents(events, days);
  const range = useGridScale(weekRange(all));
  const segments = placeSegments(
    all
      .filter((item) => inRange(item, range))
      .map((item) => ({ ...item, startMinute: Math.max(item.startMinute, range.start) })),
  );
  const groups = dayGroups(events, days);
  const hours = rangeHours(range);
  return (
    <section className="calendar-week planning-week" aria-label="Calendrier de la semaine">
      <div className="calendar-week-scroll">
        <div
          className="calendar-week-grid"
          style={
            {
              '--calendar-height': `${gridHeight(range)}px`,
              '--hour-height': `${range.hour}px`,
            } as CSSProperties
          }
        >
          <div className="calendar-corner">Paris</div>
          {days.map((day) => (
            <button
              className={`calendar-day-heading${day === current ? ' today' : ''}${day === selected ? ' selected-day' : ''}`}
              key={day}
              aria-pressed={day === selected}
              aria-label={`Voir le ${dayLabel(day)}`}
              onClick={() => select(day)}
            >
              <span>{weekday(day)}</span>
              <strong>{Number(day.slice(8))}</strong>
            </button>
          ))}
          <div className="calendar-hours" aria-hidden="true">
            {hours.map((hour) => (
              <span key={hour} style={{ top: gridTop(hour * 60, range) }}>
                {String(hour % 24).padStart(2, '0')}:00
              </span>
            ))}
          </div>
          {days.map((day) => {
            const items = segments.filter((item) => item.day === day);
            return (
              <section
                className={`calendar-time-column${day === current ? ' today' : ''}${day === selected ? ' selected-day' : ''}`}
                key={day}
                aria-label={dayLabel(day)}
                onClick={() => select(day)}
              >
                {!items.length && <p className="calendar-day-empty">Aucun événement</p>}
                {items.map((item) => (
                  <CalendarEvent
                    key={item.event.id}
                    event={item.event}
                    day={day}
                    className="calendar-time-event"
                    style={
                      {
                        top: gridTop(item.startMinute, range),
                        height: cardHeight(item, range),
                        '--title-lines': titleLines(
                          cardHeight(item, range),
                          CARD_METRICS,
                          item.event.kickoff_at ? 2 : 1,
                        ),
                        left: `calc(${(item.lane / item.lanes) * 100}% + 3px)`,
                        width: `calc(${100 / item.lanes}% - 6px)`,
                      } as CSSProperties
                    }
                    continuation={item.continuesBefore || item.continuesAfter}
                  />
                ))}
              </section>
            );
          })}
        </div>
      </div>
      <SelectedDay day={selected} events={groups.get(selected) ?? []} />
    </section>
  );
}

/** Événements de chaque jour affiché, une activité sur plusieurs jours comptant pour chacun. */
function dayGroups(events: Event[], days: string[]): Map<string, Event[]> {
  const segments = splitEvents(events, days);
  return new Map(
    days.map((day) => [day, segments.filter((item) => item.day === day).map((item) => item.event)]),
  );
}

function OriginDots({ events }: { events: Event[] }) {
  return (
    <span className="calendar-month-dots" aria-hidden="true">
      {events.some((item) => item.ffvb_match_id) && <i className="origin-ffvb calendar-dot" />}
      {events.some((item) => !item.ffvb_match_id) && <i className="origin-local calendar-dot" />}
    </span>
  );
}

function SelectedDay({ day, events }: { day: string; events: Event[] }) {
  return (
    <section
      className="calendar-selected-day club-day"
      aria-label={`Événements du ${dayLabel(day)}`}
    >
      <h3>{dayLabel(day)}</h3>
      {events.length ? (
        <ul className="club-events">
          {events.map((event) => (
            <EventRow key={event.id} event={event} />
          ))}
        </ul>
      ) : (
        <Empty>Aucun événement ce jour avec ces filtres.</Empty>
      )}
    </section>
  );
}

function CalendarEvent({
  event,
  day,
  style,
  className = '',
  continuation = false,
}: {
  event: Event;
  /** Jour de la case : ouvrir l’événement sélectionne aussi ce jour. */
  day: string;
  style?: CSSProperties;
  className?: string;
  continuation?: boolean;
}) {
  const link = useEventLink();
  const place = usePlace();
  const source = event.ffvb_match_id ? 'FFVB' : 'Local';
  const status = eventStatus(event);
  const label = `${event.title}, ${source}, ${kindLabels[event.kind]}, ${eventHours(event)}, ${place(event)}${status ? `, ${statusLabels[status].toLowerCase()}` : ''}`;
  return (
    <Link
      to={link(event.id, day)}
      // La case ne doit pas traiter ce clic : sa sélection écraserait l’ouverture de l’événement.
      onClick={(click) => click.stopPropagation()}
      className={`calendar-event origin-${event.ffvb_match_id ? 'ffvb' : 'local'}${statusClass(event)} ${className}`}
      style={style}
      aria-label={label}
      title={label}
    >
      {/* L’origine (FFVB ou local) se lit à la couleur de la carte, sans badge. */}
      {status && (
        <span className="calendar-event-meta">
          <span className={`calendar-${status}`}>{statusLabels[status]}</span>
        </span>
      )}
      <strong>{event.title}</strong>
      <span className="calendar-event-hours">{eventHours(event)}</span>
      {event.kickoff_at && (
        <span className="calendar-kickoff">{kickoffLabel(event.kickoff_at)}</span>
      )}
      {continuation && <span className="calendar-continuation">Sur plusieurs jours</span>}
    </Link>
  );
}

function MonthCalendar({
  days,
  events,
  anchor,
}: {
  days: string[];
  events: Event[];
  anchor: string;
}) {
  const current = today();
  const { selected, select } = useSelectedDay(days, anchor);
  const groups = dayGroups(events, days);
  return (
    <section className="calendar-month" aria-label="Calendrier du mois">
      <div className="calendar-month-grid">
        {days.slice(0, 7).map((day) => (
          <div className="calendar-month-weekday" key={day}>
            {weekday(day)}
          </div>
        ))}
        {days.map((day) => {
          const items = groups.get(day) ?? [];
          return (
            <section
              key={day}
              aria-label={dayLabel(day)}
              className={`calendar-month-day${day.slice(0, 7) !== anchor.slice(0, 7) ? ' outside' : ''}${day === current ? ' today' : ''}${day === selected ? ' selected-day' : ''}`}
              // Toute la case sélectionne le jour ; le bouton de date reste l’accès au clavier.
              onClick={() => select(day)}
            >
              <button
                className="calendar-date-button"
                aria-pressed={day === selected}
                aria-label={`${dayLabel(day)}, ${items.length} événement${items.length > 1 ? 's' : ''}`}
              >
                <span>{Number(day.slice(8))}</span>
                <span className="calendar-month-count">{items.length > 0 ? items.length : ''}</span>
                <OriginDots events={items} />
              </button>
              <div className="calendar-month-events">
                {items.map((event) => (
                  <CalendarEvent key={event.id} event={event} day={day} />
                ))}
              </div>
            </section>
          );
        })}
      </div>
      <SelectedDay day={selected} events={groups.get(selected) ?? []} />
    </section>
  );
}
