import { useRef, useState } from 'react';
import { FrenchCalendar } from './FrenchCalendar';

function validDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = value.split('-').map(Number);
  const date = new Date(0);
  date.setUTCFullYear(year!, month! - 1, day);
  return year! > 0 && date.toISOString().slice(0, 10) === value;
}

function frenchDate(value: string) {
  const [year, month, day] = value.slice(0, 10).split('-');
  return year && month && day ? `${day}/${month}/${year}` : '';
}

/** « 20/10/2026 18:30 » pour « 2026-10-20T18:30 » ; vide sans date. */
function frenchDateTime(value: string) {
  const date = frenchDate(value);
  return date && value.length >= 16 ? `${date} ${value.slice(11, 16)}` : date;
}

/**
 * Date saisie, avec ou sans heure : « 20/10/2026 », « 20/10/2026 18:30 », « 20/10/2026 18h30 »
 * ou « 2026-10-20T18:30 » (collé). Sans heure, celle du champ est conservée.
 */
function parseDateTime(text: string) {
  const french =
    /^\s*(\d{2})\/(\d{2})\/(\d{4})(?:\s+(?:à\s+)?([01]?\d|2[0-3])\s*[:h]\s*([0-5]\d))?\s*$/i.exec(
      text,
    );
  const iso = /^\s*(\d{4}-\d{2}-\d{2})T([01]\d|2[0-3]):([0-5]\d)\s*$/.exec(text);
  const date = french ? `${french[3]}-${french[2]}-${french[1]}` : iso?.[1];
  if (!date || !validDate(date)) return null;
  const hour = french ? french[4] : iso?.[2];
  const minute = french ? french[5] : iso?.[3];
  return { date, hour: hour?.padStart(2, '0'), minute };
}

const hours = Array.from({ length: 24 }, (_, index) => String(index).padStart(2, '0'));
const quarters = ['00', '15', '30', '45'];
/** Quarts d’heure, plus la valeur actuelle si elle n’en est pas un (horaire FFVB, ancien événement). */
function minuteOptions(current: string) {
  return current && !quarters.includes(current) ? [...quarters, current].sort() : quarters;
}

/** Date seule (AAAA-MM-JJ en interne), saisie en jj/mm/aaaa ou choisie dans le calendrier. */
export function FrenchDateField({
  id,
  label,
  value,
  onChange,
  required,
  disabled,
  describedBy,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  disabled?: boolean;
  describedBy?: string;
}) {
  const [draft, setDraft] = useState<{ source: string; text: string } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const text = draft?.source === value ? draft.text : frenchDate(value);

  function choose(next: string) {
    setDraft(null);
    input.current?.setCustomValidity('');
    onChange(next);
  }

  return (
    <div className="admin-datetime-fr">
      <label htmlFor={id}>{label}</label>
      <div className="admin-date-controls">
        <input
          ref={input}
          id={id}
          type="text"
          inputMode="numeric"
          placeholder="jj/mm/aaaa"
          required={required}
          disabled={disabled}
          aria-describedby={describedBy}
          value={text}
          onInvalid={(event) => {
            if (!text)
              event.currentTarget.setCustomValidity('Saisissez une date au format jj/mm/aaaa.');
          }}
          onChange={(event) => {
            const next = event.target.value;
            const french = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(next);
            const nextDate = french ? `${french[3]}-${french[2]}-${french[1]}` : next;
            if (validDate(nextDate)) {
              choose(nextDate);
            } else {
              event.target.setCustomValidity(
                next ? 'Saisissez une date valide au format jj/mm/aaaa.' : '',
              );
              setDraft({ source: '', text: next });
              onChange('');
            }
          }}
        />
        <FrenchCalendar
          label={label}
          value={validDate(value) ? value : ''}
          onChange={choose}
          disabled={disabled}
        />
      </div>
    </div>
  );
}

export function FrenchDateTimeField({
  id,
  label,
  value,
  onChange,
  required,
  disabled,
  describedBy,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  disabled?: boolean;
  describedBy?: string;
}) {
  // Seule une saisie en cours a besoin d’un état local ; les valeurs valides viennent du parent.
  const [draft, setDraft] = useState<{ source: string; text: string } | null>(null);
  const [pendingTime, setPendingTime] = useState({ hour: '00', minute: '00' });
  const input = useRef<HTMLInputElement>(null);
  const date = value.slice(0, 10);
  const hour = value ? value.slice(11, 13) : pendingTime.hour;
  const minute = value ? value.slice(14, 16) : pendingTime.minute;
  const text = draft?.source === value ? draft.text : frenchDateTime(value);
  const controlLabel = label.replace(/\s*\(Europe\/Paris\)$/, '');

  function chooseDate(next: string) {
    const result = next ? `${next}T${hour}:${minute}` : '';
    setPendingTime({ hour, minute });
    setDraft(null);
    input.current?.setCustomValidity('');
    onChange(result);
  }

  function chooseTime(part: 'hour' | 'minute', next: string) {
    const time = { hour, minute, [part]: next };
    setPendingTime(time);
    setDraft(null);
    if (value) onChange(`${date}T${time.hour}:${time.minute}`);
  }

  return (
    <div className="admin-datetime-fr">
      <label htmlFor={id}>{label}</label>
      <div className="admin-date-controls">
        <input
          ref={input}
          id={id}
          type="text"
          inputMode="numeric"
          placeholder="jj/mm/aaaa hh:mm"
          required={required}
          disabled={disabled}
          aria-describedby={describedBy}
          value={text}
          onInvalid={(event) => {
            if (!text)
              event.currentTarget.setCustomValidity(
                'Saisissez une date au format jj/mm/aaaa, suivie de l’heure hh:mm.',
              );
          }}
          // La saisie terminée s’affiche avec son heure, même tapée sans elle.
          onBlur={() => setDraft(null)}
          onChange={(event) => {
            const next = event.target.value;
            const parsed = parseDateTime(next);
            if (parsed) {
              const result = `${parsed.date}T${parsed.hour ?? hour}:${parsed.minute ?? minute}`;
              event.target.setCustomValidity('');
              setDraft({ source: result, text: next });
              onChange(result);
            } else {
              event.target.setCustomValidity(
                next
                  ? 'Saisissez une date valide au format jj/mm/aaaa, suivie de l’heure hh:mm.'
                  : '',
              );
              setPendingTime({ hour, minute });
              setDraft({ source: '', text: next });
              onChange('');
            }
          }}
        />
        <FrenchCalendar
          label={controlLabel}
          value={validDate(date) ? date : ''}
          onChange={chooseDate}
          disabled={disabled}
          withTime
        >
          <div className="french-calendar-time">
            <label>
              <span>Heure</span>
              <select
                aria-label={`Heure de ${controlLabel}`}
                value={hour}
                onChange={(event) => chooseTime('hour', event.target.value)}
              >
                {hours.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </label>
            <span aria-hidden="true">h</span>
            <label>
              <span>Minutes</span>
              <select
                aria-label={`Minutes de ${controlLabel}`}
                value={minute}
                onChange={(event) => chooseTime('minute', event.target.value)}
              >
                {minuteOptions(minute).map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </FrenchCalendar>
      </div>
    </div>
  );
}

/** Heure seule au format 24 heures (HH:MM), sans dépendre de la langue du navigateur. */
export function FrenchTimeField({
  id,
  label,
  value,
  onChange,
  required,
  disabled,
  describedBy,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  required?: boolean;
  disabled?: boolean;
  describedBy?: string;
}) {
  const match = /^([01]\d|2[0-3]):([0-5]\d)/.exec(value);
  const hour = match?.[1] ?? '';
  const minute = match?.[2] ?? '';
  const common = { disabled, required, 'aria-describedby': describedBy };

  function choose(part: 'hour' | 'minute', next: string) {
    const time = { hour: hour || '00', minute: minute || '00', [part]: next };
    onChange(next ? `${time.hour}:${time.minute}` : '');
  }

  return (
    <div className="admin-datetime-fr">
      <label htmlFor={id}>{label}</label>
      <div className="admin-time-controls">
        <select
          {...common}
          id={id}
          value={hour}
          onChange={(event) => choose('hour', event.target.value)}
        >
          {!hour && <option value="">--</option>}
          {hours.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
        <span aria-hidden="true">h</span>
        <select
          {...common}
          aria-label={`Minutes de ${label}`}
          value={minute}
          onChange={(event) => choose('minute', event.target.value)}
        >
          {!minute && <option value="">--</option>}
          {minuteOptions(minute).map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}
