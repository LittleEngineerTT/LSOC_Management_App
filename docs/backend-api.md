# Contrat API V1 pour le frontend

La source des schémas est [backend/openapi.json](../backend/openapi.json), également exposée par l’API à `/api/openapi.json`. Swagger se trouve à `/api/docs`, ReDoc à `/api/redoc` ; `/docs` et `/openapi.json` y redirigent, en production comme en local. Les routes métier commencent par `/api/v1`. JSON, interface métier française, dates ISO 8601 avec fuseau, identifiants opaques sous forme de chaînes. Les dates sans fuseau sont rejetées. Les horaires doivent être affichés dans Europe/Paris.

## Connexion et erreurs

```ts
const loginResponse = await fetch("http://localhost:8000/api/v1/auth/login", {
  method: "POST",
  credentials: "include",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ username, password }),
});
if (!loginResponse.ok) throw new Error("Connexion refusée");
const { user, csrf_token, second_factor } = await loginResponse.json();
// second_factor non nul : la session n’ouvre rien tant que le code SMS n’est pas saisi.
// mode "enroll" : POST /auth/second-factor/phone { phone } envoie d’abord un code au numéro saisi.
const verified = await fetch("http://localhost:8000/api/v1/auth/second-factor/verify", {
  method: "POST",
  credentials: "include",
  headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
  body: JSON.stringify({ code }),
});
const { csrf_token: sessionCsrf } = await verified.json(); // nouvelle session, nouveau jeton

// Pour toutes les mutations authentifiées :
const response = await fetch("http://localhost:8000/api/v1/events/" + eventId, {
  method: "PATCH",
  credentials: "include",
  headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
  body: JSON.stringify({ base_version: event.version, changes: { title: "Séance déplacée" } }),
});
```

Le cookie `lsoc_session` est HttpOnly. Le jeton CSRF est aussi disponible dans le cookie `lsoc_csrf`, lisible après rechargement sur le même hôte. Connexion : `POST /auth/login`, état courant : `GET /auth/me`, déconnexion : `POST /auth/logout`. La session expire après `LSOC_SESSION_IDLE_DAYS` jours sans activité (30 par défaut, soit un mois) : chaque requête authentifiée repousse l’échéance, au plus une fois par heure, et renouvelle alors les deux cookies. `GET /unread`, interrogé automatiquement, ne compte pas comme une activité. Une expiration renvoie 401 ; le frontend revient à la connexion. La protection CSRF renvoie 403 et ne doit pas être contournée. Le `POST /auth/logout` exige également le jeton CSRF.

### Vérification en deux étapes par SMS

Obligatoire pour tous les comptes. `POST /auth/login` ne fait que vérifier le mot de passe : il ouvre une session « en attente » de 15 minutes et renvoie `second_factor`. Toute autre route répond 401 avec cette session ; seules la déconnexion et les routes ci-dessous l’acceptent (jeton CSRF exigé).

- `second_factor.mode = "verify"` : un code à 6 chiffres part au numéro du compte, masqué dans `phone_hint`.
- `second_factor.mode = "enroll"` : le compte n’a pas de numéro (comptes antérieurs à la 2FA, nouveaux comptes, numéro réinitialisé). `POST /auth/second-factor/phone { phone }` envoie un code au numéro saisi, français (`06…`) ou international (`+32…`) ; il n’est enregistré qu’une fois le code saisi. Un même numéro peut servir à plusieurs comptes.
- `POST /auth/second-factor/verify { code }` : 200 avec `user` et un nouveau `csrf_token` ; le cookie de session est remplacé par une session complète. Code faux : 400, essais restants dans `detail`.
- `POST /auth/second-factor/resend` : nouveau code, après 30 s d’attente.

Un code vaut 10 minutes et 5 essais ; 5 envois au plus par connexion, 10 SMS par heure et par compte (429 au-delà). `DELETE /users/{id}/phone` (administrateur) oublie le numéro d’un téléphone perdu et ferme les sessions du compte ; `UserView.sms_enrolled` indique si un numéro est vérifié. Les SMS passent par la passerelle `LSOC_SMS_URL` avec la clé `LSOC_SMS_API_KEY`.

| Statut | Signification |
| --- | --- |
| 200 / 201 / 202 | Lecture ou modification / création / activation ou récupération en attente |
| 204 | Suppression, retrait de suivi, déconnexion ; aucun corps JSON |
| 400 | Lien d’activation/récupération invalide ou expiré |
| 401 | Connexion nécessaire ou identifiants invalides |
| 403 | Permission ou jeton CSRF insuffisant |
| 404 | Ressource inexistante |
| 409 | Version obsolète, capacité dépassée, confirmation FFVB nécessaire, doublon ou ressource liée |
| 422 | Entrée invalide ; erreurs de validation dans `detail` |
| 429 | Limitation des tentatives d’authentification ; `Retry-After` |

`POST /events/{id}/cancellation` (`base_version`, `reason` facultatif : `capacity`) annule un événement et `DELETE /events/{id}/cancellation?base_version=` le rétablit ; réservés aux administrateurs et aux référents, sans exiger la modification directe. L’événement porte `cancel_reason` (`unavailability`, `capacity`, `admin`, `referent`, vide s’il n’est pas annulé) et `cancel_note` (titre de l’indisponibilité) ; la fiche affiche ce motif au-dessus des questions. L’historique garde les actions `cancel` et `reopen`.

Les erreurs métier utilisent `{"detail": "message"}` ou un objet dans `detail`. Pour la capacité : `detail.code="capacity_exceeded"` avec `segments`, ou `events` pour une série. Chaque segment contient dates, occupation, disponibilité et dépassement. Pour une version obsolète : `detail.code="stale_version"` et `current_version`. Recharger l’événement et demander à l’utilisateur de réexaminer sa modification. Un admin peut confirmer un dépassement avec `force=true` ; le forçage est historisé. Un match FFVB n’est jamais refusé ni annulé pour dépassement : il est historisé comme forcé et les administrateurs reçoivent une alerte « Capacité dépassée » pour le match et pour chaque match pris dans un dépassement causé par un autre événement. Deux matchs FFVB qui se chevauchent s’additionnent comme tout autre événement et déclenchent donc ce conflit.

## Comptes et catalogue

L’identifiant interne d’un compte (`id`) est son numéro de licence. À défaut, c’est un identifiant temporaire `initiale-prénom-section` : section de sa première équipe ou `sans-section`, chaque partie raccourcie pour tenir en 36 caractères, et suffixe de trois lettres en cas de doublon.
- **Recalcul** : l’identifiant change quand le numéro de licence est saisi, modifié ou retiré, quand le prénom ou le nom change, ou quand les équipes d’un compte sans licence changent.
- **Propagation** : clés étrangères (`ON UPDATE CASCADE`) et identifiants stockés en JSON (historique, demandes, protections FFVB) suivent.
- **Réponses** : `POST /users/{id}/assignments` renvoie le rattachement avec le nouvel `user_id`, et `DELETE /users/{id}/assignments/{aid}` renvoie le compte à jour (200).

`POST /users` exige `last_name`, dont seule l’initiale est conservée (`last_initial`) ; `PUT /users/{id}` l’accepte facultativement. `sex` est facultatif : `"M"`, `"F"` ou `null` (absent vaut `null`). Un même prénom avec la même initiale dans une section déclenche une alerte admin `duplicate_user`.

Un compte sans numéro de licence se connecte et utilise l’application normalement : il n’a simplement pas de licence.

| Routes | Usage |
| --- | --- |
| `GET/POST /users`, `GET/PUT/DELETE /users/{id}` | Administration des comptes ; aucun e-mail privé exposé par ces réponses |
| `POST/DELETE /users/{id}/invitation` | Régénérer un lien ou révoquer les liens d’un compte inactif |
| `POST /auth/activate` | `{token,username,password}` ; active immédiatement le compte |
| `PUT /users/{id}/username` | Admin : changer un identifiant et révoquer les sessions |
| `POST /users/{id}/password-reset` | Admin : générer un lien de récupération à transmettre à l’utilisateur |
| `POST /auth/reset-password` | `{token,password}` ; révoque les sessions |
| `GET /profiles/{id}` | Profil visible : identifiant, prénom, catégorie ; aucun rôle, droit privé ou e-mail |
| `GET/POST /users/{id}/assignments`, `PUT/DELETE /users/{id}/assignments/{assignment}` | Rattachements joueur/coach ; lecture pour le compte concerné ou l’admin. Un joueur peut avoir un `number` (1 à 99, unique dans l’équipe, sinon 409) et un `position_id` ; `PUT` (admin) les modifie, 422 pour un coach |
| `PUT /preferences` | Adresse `email` facultative et préférences `followed_email`, `referent_email`, `admin_email` ; `admin_email_topics` : sujets d’administration voulus par e-mail (`contact_request`, `change_request`, `ffvb`…), nul pour tous |
| `GET/POST /sections`, `PUT/DELETE /sections/{id}`, `GET /sections/{id}/deletion` | Groupes de pratique |
| `GET/POST /teams`, `PUT/DELETE /teams/{id}`, `GET /teams/{id}/deletion` | Équipes rattachées à une section et référent par défaut des matchs |
| `GET/POST /gymnasiums`, `PUT/DELETE /gymnasiums/{id}` | Gymnases et capacité entière positive |
| `GET/POST /positions`, `PUT/DELETE /positions/{id}` | Postes attribuables aux joueurs (admin) ; supprimer un poste le retire des joueurs |

Rôles cumulables : `member`, `coach`, `admin`. Catégories : `M18`, `M21`, `adult`, `M15`, `M13`, `M11`, `M9`. Un compte avec le rôle `member` doit être M18 ou plus ; un coach seul n’a pas cette restriction. Invitation : sept jours, usage unique. Récupération : sept jours, usage unique, un nouveau lien remplaçant le précédent. Mot de passe : 12 à 128 caractères. Le premier admin se crée avec la commande locale `lsoc create-admin`.

`POST /users` retourne `user`, `invitation_token`, `invitation_url` : le lien est copiable par l’admin. Une invitation n’accorde aucun accès au planning. Régénération et activation concurrentes sont sérialisées ; un compte actif ne peut plus être réinvité.

Les suppressions de sections, équipes et gymnases encore utilisés sont refusées par 409. Les comptes sont supprimés avec purge des données privées, des rattachements, suivis et travaux d’e-mail. Les événements deviennent sans référent et sont signalés aux admins ; les actions historiques conservent seulement le prénom de leur auteur.

Supprimer une section (`DELETE /sections/{id}`) supprime aussi ses équipes ; supprimer une équipe (`DELETE /teams/{id}`) supprime avec elle, définitivement : ses sources FFVB et leurs matchs, les événements qu’elle seule organise (ou, pour une section, ceux que ses seules sections concernent sans équipe organisatrice), avec leur historique, leurs inscriptions et leurs questions, les rattachements de membres et les demandes de coach. Un événement partagé avec une autre section ou équipe est conservé sans elle (modification historisée) ; les ouvertures aux inscriptions et places réservées qui la visent sont retirées, avec les inscriptions faites sur ces places. Les comptes des membres sont conservés. `GET …/deletion` (admin) détaille ce que la suppression emporterait : `teams`, `events` (dont `matches`), `sources`, `detached`, `assignments`, `requests`.

Changer le référent d’une équipe (`PUT /teams/{id}`) le reporte sur ses événements, passés compris. Sont concernés ses matchs FFVB et les événements nés de ses demandes, lorsqu’ils avaient l’ancien référent ou aucun ; un référent choisi explicitement pour un événement est conservé. Chaque report est historisé, sans notification ni e-mail : un changement de coach ou de référent d’équipe ne compte pas comme une modification des événements. La migration 0009 rattrape les matchs FFVB restés sur un ancien référent. Rattacher un compte comme coach à une équipe (`kind="coach"`) le rend référent de l’équipe ; retirer ce rattachement le retire des référents de l’équipe et de ses événements, et une équipe restée sans référent est signalée aux admins.

## Planning et validation

`GET /events` accepte `starts_at`, `ends_at`, `gymnasium_id`, `section_id`, `series_id`, `include_cancelled`, `limit` et `offset`. Les deux dates filtrent les événements chevauchant la période. Les listes paginées acceptent un maximum de 500 éléments et retournent un tableau. L’ordre du planning est chronologique.

Créer un événement, admin uniquement :

```json
{
  "title": "Entraînement loisir",
  "kind": "training",
  "section_ids": ["section-id"],
  "gymnasium_id": "gymnasium-id",
  "location": "",
  "starts_at": "2026-10-15T18:00:00+02:00",
  "ends_at": "2026-10-15T20:00:00+02:00",
  "courts": 2,
  "referent_id": "active-user-id",
  "direct_edit": false
}
```

Types : `training`, `match`, `other`. Un événement extérieur utilise `gymnasium_id=null`, un `location` textuel et `courts=0`. Un événement dans un gymnase local réserve au moins un terrain. Le droit `direct_edit` appartient à l’événement ; le changement de référent le remet à false sauf attribution explicite par un admin.

| Routes | Usage |
| --- | --- |
| `GET/POST /events`, `GET/PATCH /events/{id}` | Consulter, créer, modifier ; `PATCH` reçoit `base_version` et `changes` |
| `POST /events/{id}/change-requests` | Proposer des changements sans modifier le planning |
| `GET /change-requests` | Admin : toutes les demandes ; adhérent : ses propres demandes |
| `POST /change-requests/{id}/decision` | Admin : `{accept,reason,force,acknowledge_ffvb}` ; décision datée et attribuée |
| `GET /events/{id}/history` | Révisions, valeurs avant/après, origine, auteur, forçage et décisions |
| `POST /events/{id}/history/{revision}/restore` | Admin : `base_version` et liste explicite `fields` à restaurer |
| `POST /series` | `{event,until,weekdays?,force}` ; occurrences hebdomadaires matérialisées aux jours `weekdays` (0 = lundi … 6 = dimanche, par défaut le jour du premier événement), heure locale de Paris conservée, deux ans maximum |
| `DELETE /events/{id}?scope=event|following` | Admin : supprime l’événement, ou celui-ci et les suivants de sa série ; une série vidée disparaît. Historique, demandes, questions, suivis et inscriptions sont effacés ; les personnes qui suivent l’événement ou y sont inscrites et le référent sont notifiés. Un match FFVB renvoie 409 : il s’annule, ou disparaît avec sa source |
| `PATCH /series/{id}` | `from_event_id`, `base_version`, `changes`, `include_exceptions`, `force` |
| `GET/POST /availability-blocks`, `PUT/DELETE /availability-blocks/{id}` | Indisponibilités partielles ou totales ; admin pour les mutations |
| `GET /gymnasiums/{id}/availability?starts_at=…&ends_at=…` | Capacité et segments d’occupation de la période |

Le statut de coach ne suffit pas pour modifier une séance : il faut être son référent. Un référent sans `direct_edit` passe par une demande. Un admin accepte ou refuse ; une demande obsolète doit être réexaminée. Les champs d’administration restent réservés aux admins même pour un référent autorisé.

Annuler un événement avec `changes.cancelled=true` libère sa réservation et conserve son historique. Une modification individuelle d’une occurrence crée une exception. Une modification de série conserve par défaut les exceptions et vérifie les droits sur chaque occurrence. Les déplacements horaires appliquent le même décalage d’heure locale à toute la sélection. Les réservations sont vérifiées sur le résultat final de la série, puis appliquées atomiquement. Les heures inexistantes au passage à l’heure d’été sont refusées.

Un blocage comporte `gymnasium_id`, `title`, `starts_at`, `ends_at`, `courts`. Il peut créer un dépassement sur des événements existants ; les admins sont alors alertés. Une baisse de capacité d’un gymnase déclenche également ces alertes. Les disponibilités exposent toujours une valeur au moins nulle et une quantité excédentaire distincte.

## Demandes de création des coachs

Un compte actif peut proposer un événement pour une équipe dont il est référent, ou, avec le rôle coach, à laquelle il est rattaché comme coach (`kind="coach"`). Le serveur déduit la section et le référent ; la demande ne crée aucun événement ni réservation avant validation. À la validation, le demandeur doit encore être coach ou administrateur et référent ou coach de l’équipe (409 ou 403 sinon) : un refus reste toujours possible.

| Routes | Usage |
| --- | --- |
| `POST /event-requests` | `team_id`, `title`, `description`, `kind`, `starts_at`, `ends_at`, `gymnasium_id`, `location`, `courts`, `registration_section_ids`, `registration_team_ids`, `registration_limit`, `note` |
| `POST /event-requests` (récurrence) | `until` et `weekdays` facultatifs, comme `POST /series` : l’acceptation crée toute la série et `event_id` désigne sa première occurrence |
| `GET /event-requests?status=pending` | Ses demandes ; toutes pour un admin. `status=` retourne tous les états, pagination `limit`/`offset` |
| `GET /event-requests/{id}` | Auteur ou admin uniquement |
| `POST /event-requests/{id}/decision` | Admin : `{accept,reason,force,acknowledge_ffvb:false}` |

Un événement porte une `description` libre (2000 caractères, vide par défaut), modifiable comme le titre et reprise de la proposition à l’acceptation ; `note` reste un message aux admins, non publié. Les vues contiennent `proposal`, l’auteur, l’équipe, la note, l’état, le motif et la date de décision et `event_id` après acceptation. Une acceptation vérifie à nouveau le rôle, le rattachement, les références et la capacité. Elle crée exactement un événement, même en cas de décisions concurrentes ; une demande traitée renvoie 409. Seul un admin peut forcer un dépassement, avec historique. Le refus reste possible si le coach a perdu ses droits. L’ouverture à une équipe n’ouvre pas les autres équipes de sa section ; les équipes et sections choisies se cumulent, avec une limite globale d’inscrits.

## Licences

| Routes | Usage |
| --- | --- |
| `GET /licenses/me` | Statut de sa licence (`none`, `in_progress`, `payment_pending`, `active`), sans numéro |
| `GET /licenses?section_id=&team_id=&missing=true` | Admin : comptes actifs avec numéro, statut, équipes et `missing` |
| `PUT /licenses/{user_id}` | Admin : `{number, status?, coach_status?}` |

Chaque personne a un seul numéro, commun à ses deux licences : `status` (joueur) et `coach_status` (coach). `PUT` accepte `{number, status?, coach_status?}`, et un statut absent reste inchangé. Tout statut peut être choisi directement, `active` compris : il n’y a plus d’étape préalable. La licence coach n’a pas de statut `payment_pending`. Une licence active exige un numéro. `GET /licenses?kind=coach` ne liste que les comptes avec le rôle ou un rattachement coach ; `missing` y signale un coach rattaché sans licence coach active. `GET /licenses/me` renvoie `{status, coach_status, coach}`. Le numéro est unique (409). Un filtre de section ou d’équipe limite la liste aux comptes rattachés à ce périmètre. `missing` signale un joueur rattaché à une équipe du périmètre dont la licence n’est pas active ; coachs et comptes sans équipe n’en ont pas. L’adhérent reçoit une notification, sans e-mail, à chaque changement de statut. La suppression d’un compte efface sa licence (migration 0011).

## Photos des entraîneurs

| Route | Rôle |
|---|---|
| `PUT /me/photo` | Le coach connecté dépose ou remplace sa photo |
| `DELETE /me/photo` | Le coach connecté retire sa photo |
| `PUT /users/{id}/photo` | Un administrateur dépose la photo d’un coach (à la création du compte…) |
| `DELETE /users/{id}/photo` | Un administrateur retire la photo d’un coach |
| `GET /photos/{nom}` | Photo d’un entraîneur, publique, sur le domaine du site |

Facultative, la photo est réservée aux comptes ayant le rôle coach (409 sinon). Le corps est l’image brute, `Content-Type` `image/jpeg`, `image/png` ou `image/webp`, 5 Mo au plus (413) ; un contenu qui ne correspond pas au type annoncé est refusé (415). Elle est stockée sur le S3 sous `photos/` et un nom aléatoire de 64 caractères hexadécimaux, puis servie par `GET /photos/{nom}` (type reconnu à la signature, cache permanent, 404 pour tout autre nom) : le navigateur la charge depuis le domaine du site, comme les photos d’équipe, la CSP n’autorisant que `img-src 'self'`. La précédente est effacée après la validation. Sans stockage configuré : 503. `photo_url` (`/api/v1/photos/…`, nul sans photo) figure dans les comptes (`/auth/me`, `/users`) et `photo` dans `GET /public/staff` pour les entraîneurs. Retirer le rôle coach ou supprimer le compte efface la photo (migration 0032).

## Séances ouvertes et inscriptions

Un événement porte `registration_section_ids` (sections ouvertes), `registration_team_ids` (équipes ouvertes), `registration_limit` (obligatoire dès qu’une section ou équipe est ouverte, de 1 à 1000) et `registration_count` (lecture seule). Seul un admin modifie ces champs, qui suivent les règles habituelles de création, de série, d’historique et de restauration. La limite ne peut pas descendre sous le nombre d’inscrits ; fermer une séance conserve les inscriptions existantes. Les sections concernées (`section_ids`) et les équipes organisatrices sont facultatives si au moins une section ou équipe est ouverte aux inscriptions ; sinon 422. Le frontend demande alors une confirmation : l’événement n’a pas de catégorie organisatrice.

| Routes | Usage |
| --- | --- |
| `GET /events/{id}/registrations` | `{open, limit, count, registered, eligible, participants}` ; `participants` (prénoms) seulement pour un admin ou le référent, sinon `null` |
| `POST /events/{id}/registration` | S’inscrire ; idempotent |
| `DELETE /events/{id}/registration` | Se désinscrire avant le début |
| `DELETE /events/{id}/registrations/{user_id}` | Admin : retirer une inscription ; l’adhérent est notifié |
| `GET /registrations` | Inscriptions du compte connecté |

L’inscription exige le rôle `member`, un rattachement (joueur ou coach) à une équipe explicitement ouverte ou appartenant à une section ouverte, une séance ni annulée ni commencée, et une place libre. Erreurs : `403` hors équipe/section ouverte, `409 {code: "registration_closed"}` (fermée, annulée ou commencée) et `409 {code: "registration_full"}` (limite atteinte). Les inscriptions sont sérialisées par le verrou du planning, si bien que des demandes simultanées ne dépassent jamais la limite. Un inscrit reçoit les notifications de modification de la séance comme s’il la suivait. La suppression d’un compte efface ses inscriptions.

### Places réservées

`registration_quotas` (admin, 20 lots au plus) ajoute des places à l’ouverture classique, cumulables : chaque lot `{id, section_id, position_ids, limit}` ouvre `limit` places (1 à 1000) aux membres d’une équipe de la section qui demandent l’un des postes. Un lot n’entre pas dans `registration_limit`, qui reste obligatoire seulement si une section ou une équipe est ouverte ; des places réservées suffisent à ouvrir un événement sans section organisatrice. À l’enregistrement, un lot sans `id` (ou d’`id` inconnu, comme sur les autres occurrences d’une série) en reçoit un ; un lot gardé conserve le sien. Retirer un lot qui a des demandes ou des inscrits, ou réduire ses places sous ses inscrits : 422. Une section ou un poste utilisés par des places réservées ne se suppriment pas (409) (migration 0033).

Une demande occupe le premier lot non complet de la section du joueur qui contient le poste demandé, sinon l’ouverture classique s’il y a droit (`quota_id` nul) ; sinon `409 registration_full` (lots complets) ou `403` (poste non réservé à sa section). À l’acceptation, si son lot s’est rempli, la demande passe sur d’autres places encore libres pour ce joueur et ce poste. Le résumé `GET /events/{id}/registrations` ajoute `quotas` (chaque lot et `count`, ses inscrits acceptés ; `count` du résumé les inclut), `allowed_position_ids` (postes proposés au compte, nul : tous) et, pour chaque participant, `quota_id`, `team_position_ids` (ses postes en équipe) et `position_warning` : vrai si le poste demandé n’est pas son poste en équipe. L’alerte de demande le signale alors au coach (« Attention : poste habituel en équipe : … »).

Les demandes d’inscription figurent aussi dans `GET /requests` (`kind: "registration"`, statuts `pending`, `accepted`, `rejected`) : toutes pour un admin, celles des événements dont il est référent pour un autre compte. `actor_id` y est le joueur, `link` l’événement et `position_warning` signale un poste différent de celui en équipe. Elles se décident depuis la messagerie (« Demandes ») comme depuis l’événement, par la même route `POST /events/{id}/registrations/{user_id}/decision` : une demande traitée à un endroit l’est aussi à l’autre.

## Suivis, questions et notifications

| Routes | Usage |
| --- | --- |
| `GET /follows` | Suivis du compte connecté |
| `POST/DELETE /events/{id}/follow` et `/series/{id}/follow` | Suivre une occurrence ou les occurrences présentes/futures d’une série |
| `POST /events/{id}/questions` | Créer/réutiliser son fil et envoyer `{body}` |
| `GET /questions`, `GET/POST /questions/{id}/messages` | Lire les fils autorisés et répondre |
| `POST /questions/{id}/read` | Marquer les messages reçus comme lus |
| `DELETE /questions/{id}` | Supprimer la conversation de sa propre messagerie : elle disparaît des listes et des compteurs du compte, reste visible pour les autres et réapparaît à un nouveau message |
| `GET /notifications`, `POST /notifications/{id}/read` | Notifications privées du compte connecté |
| `GET /admin/email-jobs?status=pending|failed|sent` | État technique des envois ; admin uniquement, aucun corps de message ni jeton exposé |
| `POST /admin/email-jobs/{id}/retry` | Relancer un envoi non livré après correction de la configuration SMTP |

Une notification porte `body` (message libre) et `link` (écran à ouvrir). Sans `link`, elle renvoie à l’événement `event_id`. Chaque alerte « à valider » ouvre le formulaire de décision de sa demande (`/app/administration?tab=requests[&type=events]&demande={id}`). Une décision marque cette alerte comme lue chez tous les admins. Le motif saisi par l’admin est écrit dans la messagerie du référent, et du demandeur s’il est différent : dans le fil de l’événement, ou dans un fil à `subject` sans événement pour une demande d’événement refusée. La notification de décision renvoie à ce fil, et lire le fil la marque comme lue.

`GET /unread` renvoie `{messages, notifications, threads, thread_counts}` pour les pastilles du menu et de la messagerie (`thread_counts` : non-lus par fil). La lecture est explicite : `POST /questions/{id}/read` marque un fil, `POST /questions/read` tous les fils accessibles, et répondre dans un fil le marque comme lu ; ouvrir un fil ne suffit pas. `messages` compte les questions non lues des adhérents pour un admin, et les réponses reçues sur ses propres fils pour un adhérent ; `threads` liste les fils concernés. La boîte des admins est partagée : un fil ouvert par un admin est lu pour tous. Marquer un fil comme lu marque aussi comme lues ses alertes « nouvelle question », même si un autre admin avait déjà lu les messages. Un admin ne marque jamais comme lue, pour l’adhérent, la réponse d’un autre admin.

### Temps réel

`GET /live` est un flux `text/event-stream` (Server-Sent Events) réservé au compte connecté, que le frontend ouvre avec `EventSource`. Il envoie `event: unread` à chaque changement des pastilles du compte (notification créée, lue ou supprimée ; message reçu ou lu) et, à l’ouverture, pour rattraper ce qui a pu être manqué pendant une coupure ; le navigateur relit alors `GET /unread` et les listes ouvertes. Il ne transporte aucun contenu : seulement le signal. Un commentaire `: ping` part toutes les 25 s ; la session est revérifiée chaque minute (`event: session` puis fermeture si elle a pris fin) ; le flux se ferme au bout d’une heure et `EventSource` se reconnecte seul (`retry: 5000`). Comme `GET /unread`, ce chemin ne prolonge pas la session.

Le signal part de la base : toute session SQLAlchemy (API ou worker) qui écrit une notification ou un message exécute `pg_notify('lsoc_live', …)` avec les comptes concernés ; PostgreSQL ne le remet qu’à la validation de la transaction. Chaque processus de l’API n’a qu’une connexion `LISTEN`, partagée par tous ses flux, et la rouvre seule après une coupure. Sans flux (proxy qui le bloque…), le frontend relit les compteurs chaque minute ; avec le flux, toutes les cinq minutes par sécurité, ainsi qu’au retour sur l’onglet.

Le reverse proxy ne doit pas tamponner `/api/v1/live` : l’API envoie `X-Accel-Buffering: no` (nginx) et `Cache-Control: no-cache, no-transform` ; son délai de lecture doit dépasser 25 s (le défaut de 60 s convient). HTTP/2 vers le navigateur évite la limite de six connexions HTTP/1.1 par domaine quand plusieurs onglets sont ouverts.

Les questions sont privées entre l’adhérent auteur et les admins. Être référent ne donne aucun accès aux conversations privées. Révoquer `messaging_allowed` empêche d’écrire et laisse lire les échanges existants. Les réponses apparaissent dans le fil sans nouvelle catégorie d’e-mail adhérent. Les admins reçoivent l’alerte d’une nouvelle question.

Un utilisateur ne reçoit pas d’e-mail pour sa propre modification d’événement. Le référent est informé des modifications externes, selon sa préférence. Un suivi de série retiré ne supprime pas les suivis individuels explicites. Une vérification FFVB sans changement réel ne crée aucune notification de modification.

Annuler un événement ou un match qui a lieu dans les 14 prochains jours envoie `event_cancelled` (« Match annulé : … ») aux référents, aux joueurs et coachs des équipes organisatrices (sans équipe, de toutes celles des sections concernées), aux inscrits et aux personnes qui le suivent (et aux admins si l’auteur n’en est pas un), à la place de `event_changed`. Une seule alerte par annulation, une nouvelle si l’événement est rétabli puis annulé de nouveau. Annulé plus tôt, il donne un `event_changed` aux personnes qui le suivent, puis le worker prévient l’équipe 14 jours avant. Le rétablir prévient la même équipe (`event_reopened`), une fois levé un éventuel conflit, et retire les e-mails d’annulation encore en attente ; qui n’avait pas encore reçu le sien n’a que la notification. L’e-mail suit `followed_email` (et `referent_email` pour les coachs et référents) ; l’auteur de l’annulation n’en reçoit pas. Dans une série, chaque occurrence proche a son alerte.

Un événement qui passe en conflit (`event_conflict`) prévient les admins et ses référents et, s’il a lieu dans les 14 prochains jours, les coachs et référents des équipes concernées ; jamais les joueurs. Une alerte par passage en conflit, une nouvelle s’il est levé puis revient. L’accueil liste ces « Événements à risque » (en conflit ou annulés, 14 prochains jours) : tous pour un admin, ceux de ses équipes ou dont il est référent pour un coach.

Une opération d’un administrateur (modification, annulation, conflit levé, dépassement de capacité forcé) n’est pas signalée aux autres admins à ce seul titre ; ils le restent s’ils sont référents, membres de l’équipe, inscrits ou s’ils suivent l’événement. Restent signalées à tous les admins les conséquences à traiter : événement passé en conflit, capacité dépassée par un changement de gymnase ou un match FFVB, référent à réattribuer, doublon de compte.

Les alertes sont regroupées pour ne pas surcharger les comptes : dans une même opération, les matchs ajoutés depuis une source FFVB, les gymnases FFVB à associer, les matchs FFVB absents, les dépassements de capacité et les référents à réattribuer forment une seule notification par compte (`kind` du type, ou `grouped` s’ils sont mélangés), avec un décompte en titre, le détail des dix premiers dans `body` et un seul e-mail. Une synchronisation FFVB les réunit sous « Calendrier FFVB {équipe} ». Une alerte seule garde sa forme unitaire. Les modifications, annulations, suppressions et demandes à valider restent unitaires.

Les e-mails de notification ne partent pas immédiatement : chacun attend `LSOC_EMAIL_GROUP_MINUTES` (10 minutes par défaut), puis le worker envoie en un seul message tous ceux de même catégorie en attente pour le compte (capacité dépassée, annulations, modifications, suppressions, demandes, décisions, questions, alertes FFVB…). L’objet donne le nombre (« 3 événements ont une capacité dépassée »), le corps liste les vingt premiers et renvoie aux notifications de l’application, qui restent unitaires. Un e-mail seul dans sa catégorie part tel quel ; les autres e-mails (`email_jobs.category` vide) partent sans délai.

## FFVB

Configurer une fois le code du club avec `PUT /ffvb/club` (`{ "club_code": "0926620" }`), puis créer une équipe rattachée à une section avec un référent actif. Configurer une association de gymnase, puis une source :

```json
{
  "team_id": "team-id",
  "season": "2026/2027",
  "entity": "PTIDF92",
  "pool": "BRC",
  "team_number": "6",
  "team_name": "LSO COLOMBES",
  "enabled": true,
  "interval_days": 1
}
```

Gymnase local d’un match FFVB à domicile : l’association `/ffvb/gym-mappings` du nom officiel, sinon le gymnase local de même nom si l’équipe qui reçoit commence par `LSOC_FFVB_HOME_PREFIX` (« LSO COLOMBES » par défaut). Une telle rencontre compte comme jouée à domicile même si l’équipe suivie est l’équipe visiteuse. Les noms sont comparés sans accents, sans casse et à espaces près, et deux associations ne peuvent pas avoir la même clé (409). Créer, modifier ou supprimer une association, créer un gymnase ou en renommer un réapplique aussitôt ces règles aux matchs importés, sauf aux valeurs protégées par une modification locale, qui ouvrent un conflit.

`DELETE /ffvb/sources/{id}` (admin) supprime définitivement une source, ses états de match, ses conflits, ses résultats et tous les événements importés depuis elle, passés comme à venir, avec leur historique, leurs demandes, leurs questions, leurs suivis et leurs inscriptions. Leurs terrains sont libérés ; les personnes qui suivaient ces matchs, y étaient inscrites ou en étaient référentes reçoivent une notification de suppression par match. Les événements locaux ne sont pas touchés.

Chaque source peut porter ses propres `courts` (terrains réservés), `before_minutes` et `after_minutes` (marges autour du début du match). `null` suit la configuration par défaut (`GET/PUT /ffvb/defaults`), qui ne vaut que pour les imports suivants. Modifier les réglages d’une source les reporte aussitôt sur ses matchs à venir (action d’historique `source_settings`) ; une valeur modifiée à la main sur un match est conservée.

`POST /ffvb/sources/preview` accepte l’URL d’une poule ou d’une équipe, par exemple `…/vbspo_calendrier.php?saison=2026%2F2027&codent=LIIDF&poule=2MC&calend=COMPLET&equipe=9&x=6&y=9`. Avec `equipe`, seule cette équipe est proposée ; les autres paramètres sont ignorés. Les codes de match peuvent comporter une phase en lettres (`2MCA001`). Pour un match déjà joué, la FFVB affiche le score à la place du lieu : un match connu garde son lieu, un match joué jamais importé n’est pas créé.

Classements : chaque synchronisation d’une source relève aussi le classement de sa poule (points, matchs joués, gagnés, perdus, forfaits et répartition 3-0, 3-1, 3-2, 2-3, 1-3, 0-3). Une page sans classement lisible garde le précédent sans bloquer l’import du calendrier. `GET /ffvb/standings` (adhérents) et `GET /public/ffvb/standings` (invités) renvoient, pour chaque équipe dotée d’une source, la saison la plus récente : `title` (intitulé FFVB de la compétition), `club_team`, l’équipe et sa section, `updated_at` (nul tant que le classement n’a jamais été lu), `rows` et `matches` : le calendrier de l’équipe relevé sur la page FFVB à la dernière synchronisation, du plus ancien au plus récent, avec date, équipes, `location` et `score` (sets, détail des sets et points ; nul pour un match à venir). Il ne dépend pas de l’import des matchs dans le planning : un match désactivé y reste. Un match joué garde le lieu relevé auparavant ; joué avant le premier relevé, il n’a que son score.

Association locale : `POST /ffvb/gym-mappings` avec `{"official_name":"GYMNASE AMBROISE PARE","gymnasium_id":"gymnasium-id"}`. Les autres sources restent configurables via l’API.

| Routes | Usage |
| --- | --- |
| `GET/PUT /ffvb/club` | Code du club global ; modification refusée une fois configuré |
| `POST /ffvb/sources/preview` | Extraire saison, entité, poule et équipes à partir d’une URL ; formulaire manuel si données manquantes |
| `GET/POST /ffvb/sources`, `PUT /ffvb/sources/{id}` | Administration des sources et de leur fréquence |
| `POST /ffvb/sources/{id}/sync` | Vérification immédiate ; consulter `last_error` et `last_success_at` dans la réponse |
| `GET/POST /ffvb/gym-mappings`, `PUT/DELETE /ffvb/gym-mappings/{id}` | Correspondances des noms FFVB avec les gymnases locaux |
| `GET /ffvb/matches?event_id=…` | État officiel, dernière vérification, protections, suspension, désactivation et absence du match |
| `GET /ffvb/conflicts` | Conflits ouverts visibles aux admins |
| `POST /ffvb/conflicts/{id}/resolve` | `accept_ffvb`, `suspend_48h` ou `disable` |
| `POST /ffvb/matches/{id}/reactivate` | Réactiver la vérification de ce match |
| `GET/PUT /ffvb/defaults` | Marges et terrains des futurs matchs ; aucun effet rétroactif |

Un match est identifié par saison, entité et code. À domicile, trois terrains par défaut sont réservés de 75 minutes avant à 150 minutes après le début du match. `kickoff_at` représente l’horaire officiel ou sa valeur locale protégée. `starts_at` et `ends_at` représentent la réservation. `match_courts` conserve le réglage de terrains du match même si le lieu devient inconnu ; `courts` représente l’occupation effective du gymnase local. `match_courts=0` (de même `courts=0` d’une source ou de `/ffvb/defaults`) signifie « tout le gymnase » : `courts` vaut alors la capacité du gymnase, suit ses changements de capacité et de lieu, et ne lève aucune alerte de dépassement à lui seul. `occupancy_unknown=true` signale un match à domicile sans association locale. Les matchs extérieurs n’occupent aucun terrain du club.

Pour modifier date/heure/lieu d’un match importé : admin uniquement, `acknowledge_ffvb=true`, modification de `kickoff_at`, `gymnasium_id` ou `location`. Modifier les marges via `before_minutes`/`after_minutes` ; les horaires de réservation d’un match importé ne se modifient pas directement. Ces réglages sont conservés aux synchronisations suivantes.

Les champs officiels modifiés localement restent protégés. Une divergence ultérieure conserve les valeurs manuelles et ouvre un conflit ; son e-mail est envoyé uniquement à l’auteur de la modification. Une suspension dure 48 heures et conserve la protection. La vérification reprend automatiquement ; une divergence persistante rouvre le conflit. Les résolutions, suspensions, désactivations et réactivations sont historisées avec l’auteur et la date.

Une erreur réseau, une page invalide ou un match disparu conservent le planning et la dernière vérification réussie. Les matchs absents sont signalés, sans suppression automatique. Un changement officiel non protégé est appliqué même s’il provoque un dépassement de capacité, avec alerte admin. La fréquence dépend du worker actif ; la FFVB ne fournit pas ici de flux instantané.
