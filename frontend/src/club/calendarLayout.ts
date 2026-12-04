import { useEffect, useState } from 'react';
import type { Event } from '../admin/types';
import { toLocal } from '../admin/time';
import { addDays, dayStart, mondayOf } from './calendar';

/** Mesures communes aux grilles semaine du planning et d’un gymnase : même taille. Hauteur
 * minimale d’une heure ; la grille s’agrandit pour occuper une part de l’écran (useGridScale). */
export const HOUR_HEIGHT = 30;
/** Hauteur des en-têtes de jour (calendar.css), comptée dans la taille minimale. */
export const GRID_HEADING = 40;
/** Part minimale de la hauteur de l’écran occupée par la grille : téléphone, ordinateur. */
export const GRID_SCREEN_SHARE = { mobile: 0.9, desktop: 0.6 };
/** Hauteur minimale d’une carte : seul un événement très court est agrandi ; les autres
 * finissent à leur vraie heure de fin dans la grille. */
export const MIN_EVENT_MINUTES = 30;
/** Marge sous la dernière heure, pour sa graduation. */
export const GRID_BOTTOM = 20;
/** Mesures en px d’une carte de grille (bordures et marges, lignes du titre et de l’horaire). */
export const CARD_METRICS = { chrome: 6, title: 12, time: 12, gap: 1 };

/** Plage horaire affichée par une grille, en minutes depuis minuit ; fin exclusive. `hour` :
 * hauteur d’une heure en px (HOUR_HEIGHT par défaut). */
export interface HourRange {
  start: number;
  end: number;
  hour?: number;
}
const hourOf = (range: HourRange) => range.hour ?? HOUR_HEIGHT;
/** Sans événement dans la semaine : 08:00 – 22:00. */
export const DEFAULT_RANGE: HourRange = { start: 8 * 60, end: 22 * 60 };

/**
 * Plage de la semaine : de l’heure pleine du début le plus tôt à celle qui suit la fin la plus
 * tardive. La suite d’un événement commencé la veille (après minuit) ne compte pas pour le début :
 * la nuit reste masquée ; une fin après minuit compte pour minuit.
 */
export function weekRange(segments: CalendarSegment[]): HourRange {
  const starts = segments.filter((item) => !item.continuesBefore).map((item) => item.startMinute);
  if (!starts.length) return DEFAULT_RANGE;
  const start = Math.floor(Math.min(...starts) / 60) * 60;
  const ends = segments.filter((item) => item.endMinute > start).map((item) => item.endMinute);
  return { start, end: Math.min(1440, Math.ceil(Math.max(...ends) / 60) * 60) };
}
/** Hauteur de la grille pour cette plage. */
export function gridHeight(range: HourRange): number {
  return ((range.end - range.start) * hourOf(range)) / 60 + GRID_BOTTOM;
}
/** Position d’une minute dans la grille. */
export function gridTop(minute: number, range: HourRange): number {
  return ((Math.max(minute, range.start) - range.start) * hourOf(range)) / 60;
}
/** Créneau affiché dans la plage : il finit après son début et commence avant sa fin. */
export function inRange(item: { startMinute: number; endMinute: number }, range: HourRange) {
  return item.endMinute > range.start && item.startMinute < range.end;
}
/** Hauteur d’une carte : au moins MIN_EVENT_MINUTES, sans dépasser la fin de la plage. */
export function cardHeight(
  item: { startMinute: number; endMinute: number },
  range: HourRange,
): number {
  const start = Math.max(item.startMinute, range.start);
  const minutes = Math.min(
    Math.max(Math.min(item.endMinute, range.end) - start, MIN_EVENT_MINUTES),
    range.end - start,
  );
  return (minutes * hourOf(range)) / 60;
}

/**
 * Plage avec la hauteur d’une heure : au moins HOUR_HEIGHT, et assez pour que la grille (en-têtes
 * compris) occupe GRID_SCREEN_SHARE de la hauteur de l’écran (téléphone jusqu’à 900 px de large).
 * Suit le redimensionnement de la fenêtre.
 */
export function useGridScale(range: HourRange): HourRange {
  const read = () =>
    typeof window === 'undefined'
      ? { height: 0, mobile: false }
      : { height: window.innerHeight, mobile: window.innerWidth <= 900 };
  const [screen, setScreen] = useState(read);
  useEffect(() => {
    const update = () => setScreen(read());
    window.addEventListener('resize', update);
    return () => window.removeEventListener('resize', update);
  }, []);
  const share = screen.mobile ? GRID_SCREEN_SHARE.mobile : GRID_SCREEN_SHARE.desktop;
  const hours = (range.end - range.start) / 60;
  const hour = Math.max(
    HOUR_HEIGHT,
    (screen.height * share - GRID_HEADING - GRID_BOTTOM) / Math.max(hours, 1),
  );
  return { ...range, hour };
}
/** Heures pleines de la plage, graduations de la grille. */
export function rangeHours(range: HourRange): number[] {
  return Array.from(
    { length: (range.end - range.start) / 60 + 1 },
    (_, index) => range.start / 60 + index,
  );
}

/**
 * Lignes de titre d’une carte de grille horaire : tout l’espace sauf les dernières lignes,
 * gardées pour l’horaire et, d’un match, son début (`reserved`). Les mesures en px reprennent
 * le CSS de la carte (bordures et marges intérieures, hauteur de ligne du titre et des lignes
 * réservées, écart entre deux lignes).
 */
export function titleLines(
  height: number,
  card: { chrome: number; title: number; time: number; gap: number },
  reserved = 1,
): number {
  return Math.max(
    1,
    Math.floor((height - card.chrome - reserved * (card.time + card.gap)) / card.title),
  );
}

export interface CalendarSegment {
  event: Event;
  day: string;
  startMinute: number;
  endMinute: number;
  continuesBefore: boolean;
  continuesAfter: boolean;
}
export interface PlacedSegment extends CalendarSegment {
  lane: number;
  lanes: number;
}

export function monthDays(day: string): string[] {
  const first = mondayOf(`${day.slice(0, 7)}-01`);
  return Array.from({ length: 42 }, (_, index) => addDays(first, index));
}
export function shiftMonth(day: string, count: number): string {
  const date = new Date(`${day.slice(0, 7)}-01T12:00:00Z`);
  date.setUTCMonth(date.getUTCMonth() + count);
  return date.toISOString().slice(0, 10);
}
function minutes(value: string): number {
  const [hour, minute] = toLocal(value).slice(11, 16).split(':').map(Number);
  return hour! * 60 + minute!;
}

/** Split on actual Paris midnights, including summer/winter time and exclusive ends. */
export function splitEvents(events: Event[], days: string[]): CalendarSegment[] {
  return days.flatMap((day) => {
    const start = Date.parse(dayStart(day));
    const end = Date.parse(dayStart(addDays(day, 1)));
    return events.flatMap((event) => {
      const eventStart = Date.parse(event.starts_at);
      const eventEnd = Date.parse(event.ends_at);
      if (!(eventEnd > eventStart && eventEnd > start && eventStart < end)) return [];
      const startMinute = eventStart <= start ? 0 : minutes(event.starts_at);
      const endMinute = eventEnd >= end ? 1440 : minutes(event.ends_at);
      return [
        {
          event,
          day,
          startMinute,
          endMinute: Math.max(startMinute + 1, endMinute),
          continuesBefore: eventStart < start,
          continuesAfter: eventEnd > end,
        },
      ];
    });
  });
}

/** Separate overlapping cards, including the minimum height needed to read short events. */
export function placeSegments(segments: CalendarSegment[]): PlacedSegment[] {
  const placed: PlacedSegment[] = [];
  const days = [...new Set(segments.map((item) => item.day))];
  for (const day of days) {
    const sorted = segments
      .filter((item) => item.day === day)
      .sort(
        (a, b) =>
          a.startMinute - b.startMinute ||
          b.endMinute - a.endMinute ||
          a.event.id.localeCompare(b.event.id),
      );
    let group: PlacedSegment[] = [];
    let ends: number[] = [];
    let groupEnd = -1;
    function finish() {
      for (const item of group) item.lanes = ends.length;
      placed.push(...group);
      group = [];
      ends = [];
      groupEnd = -1;
    }
    for (const item of sorted) {
      if (item.startMinute >= groupEnd && group.length) finish();
      const laneEnd = Math.max(item.endMinute, item.startMinute + MIN_EVENT_MINUTES);
      let lane = ends.findIndex((end) => end <= item.startMinute);
      if (lane < 0) lane = ends.length;
      ends[lane] = laneEnd;
      groupEnd = Math.max(groupEnd, laneEnd);
      group.push({ ...item, lane, lanes: 1 });
    }
    finish();
  }
  return placed;
}
