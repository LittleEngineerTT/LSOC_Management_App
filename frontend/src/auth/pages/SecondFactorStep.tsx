import { useState, type FormEvent } from 'react';
import { ApiError, authApi, type SecondFactor } from '../../api/auth';
import { ErrorNotice, Field, Heading, Submit } from '../components';
import { useSession } from '../session';
import { useRequest } from '../useRequest';

/** Numéro saisi : chiffres, espaces, points, tirets, parenthèses, « + » en tête. */
function plausiblePhone(value: string): boolean {
  const digits = value.replace(/\D/g, '');
  return /^\+?[\d\s.\-()]+$/.test(value.trim()) && digits.length >= 9 && digits.length <= 15;
}

/** Deuxième étape de la connexion : ajout du numéro si besoin, puis code reçu par SMS. */
export function SecondFactorStep({ step }: { step: SecondFactor }) {
  const session = useSession();
  const request = useRequest();
  const [changing, setChanging] = useState(false);
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  const [fieldError, setFieldError] = useState('');
  const [notice, setNotice] = useState('');
  const askPhone = step.mode === 'enroll' && (!step.phone_hint || changing);

  /** Étape expirée (15 minutes) ou abandonnée : retour au mot de passe. */
  async function guarded(action: () => Promise<void>) {
    try {
      await action();
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) {
        session.clear();
        return;
      }
      throw failure;
    }
  }
  function csrf(): string {
    const value = session.csrfToken();
    if (!value) throw new Error('Le jeton de session est manquant. Reconnectez-vous.');
    return value;
  }
  function submitPhone(event: FormEvent) {
    event.preventDefault();
    const error = plausiblePhone(phone)
      ? ''
      : 'Saisissez un numéro de mobile, par exemple 06 12 34 56 78.';
    setFieldError(error);
    if (error) return;
    setNotice('');
    void request.run((signal) =>
      guarded(async () => {
        session.secondFactorChanged(await authApi.enrollPhone(phone.trim(), csrf(), signal));
        setChanging(false);
        setCode('');
      }),
    );
  }
  function submitCode(event: FormEvent) {
    event.preventDefault();
    const value = code.replace(/\s/g, '');
    const error = /^\d{6}$/.test(value) ? '' : 'Saisissez les 6 chiffres reçus par SMS.';
    setFieldError(error);
    if (error) return;
    setNotice('');
    void request.run((signal) =>
      guarded(async () => session.connected(await authApi.verifyCode(value, csrf(), signal))),
    );
  }
  function resend() {
    setNotice('');
    setFieldError('');
    void request.run((signal) =>
      guarded(async () => {
        session.secondFactorChanged(await authApi.resendCode(csrf(), signal));
        setCode('');
        setNotice('Un nouveau code vient d’être envoyé.');
      }),
    );
  }
  function cancel() {
    void request.run(async (signal) => {
      try {
        await session.logout(signal);
      } catch {
        session.clear();
      }
    });
  }

  if (askPhone)
    return (
      <>
        <Heading
          eyebrow="SÉCURITÉ DE VOTRE COMPTE"
          title="Ajoutez votre numéro de mobile."
          description="Chaque connexion est désormais confirmée par un code envoyé par SMS. Indiquez le numéro qui recevra ces codes : vous recevrez tout de suite un premier code pour le vérifier."
        />
        <form noValidate onSubmit={submitPhone} aria-label="Ajout du numéro de mobile">
          <ErrorNotice message={request.error} />
          <Field
            label="Numéro de mobile"
            icon="phone"
            type="tel"
            inputMode="tel"
            autoComplete="tel"
            placeholder="06 12 34 56 78"
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            error={fieldError}
            hint="Un numéro français, ou international avec son indicatif (+32…). Pour un jeune joueur, le numéro d’un parent convient."
            maxLength={30}
            required
          />
          <Submit pending={request.pending}>Recevoir le code</Submit>
        </form>
        <div className="second-factor-actions">
          {changing && (
            <button type="button" onClick={() => setChanging(false)} disabled={request.pending}>
              Revenir au code
            </button>
          )}
          <button type="button" onClick={cancel} disabled={request.pending}>
            Annuler la connexion
          </button>
        </div>
      </>
    );
  return (
    <>
      <Heading
        eyebrow="VÉRIFICATION EN DEUX ÉTAPES"
        title="Saisissez le code reçu par SMS."
        description={`Un code à 6 chiffres a été envoyé au ${step.phone_hint ?? 'numéro de votre compte'}. Il est valable 10 minutes.`}
      />
      <form noValidate onSubmit={submitCode} aria-label="Vérification par SMS">
        <ErrorNotice message={request.error} />
        {notice && (
          <p className="field-hint" role="status">
            {notice}
          </p>
        )}
        <Field
          label="Code de vérification"
          icon="lock"
          inputMode="numeric"
          autoComplete="one-time-code"
          placeholder="123456"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          error={fieldError}
          maxLength={7}
          required
        />
        <Submit pending={request.pending} progress="Vérification…">
          Valider
        </Submit>
      </form>
      <div className="second-factor-actions">
        <button type="button" onClick={resend} disabled={request.pending}>
          Renvoyer le code
        </button>
        {step.mode === 'enroll' && (
          <button
            type="button"
            onClick={() => {
              setChanging(true);
              setFieldError('');
            }}
            disabled={request.pending}
          >
            Changer de numéro
          </button>
        )}
        <button type="button" onClick={cancel} disabled={request.pending}>
          Annuler la connexion
        </button>
      </div>
      {step.mode === 'verify' && (
        <p className="form-footnote">
          Vous avez changé de téléphone ? Demandez à un administrateur du club de réinitialiser
          votre numéro.
        </p>
      )}
    </>
  );
}
