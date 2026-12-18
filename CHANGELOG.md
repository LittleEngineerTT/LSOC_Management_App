# Changelog

Les changements notables de l’application LSOC sont consignés ici. Le format suit
[Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) et la numérotation
[Semantic Versioning](https://semver.org/lang/fr/).

## [0.9.0] - 2026-12-18

### Ajouté

- **Brouillons de planning** (administrateurs) : l’onglet Brouillons du planning prépare un
  planning alternatif sur une période, titré, affiché par-dessus le vrai planning tenu à jour.
  Événements et séries s’y créent, se modifient, s’annulent ou se suppriment sans toucher au vrai
  planning, sans notification, e-mail ni historique. La fusion applique tout ou rien : elle est
  refusée, avec la liste des événements à revoir, si l’un d’eux a changé entre-temps ou si la
  capacité est dépassée (dépassement forçable) ; chaque événement modifié n’envoie qu’une
  notification. Le brouillon fusionné reste consultable, en lecture seule, avec son rapport.
  Routes `/drafts/...`, migration 0048.
- **Indisponibilités sur plusieurs gymnases** : une indisponibilité vise un, plusieurs ou tous les
  gymnases et se modifie ou se supprime en un seul bloc (`/availability-block-groups`, migration
  0046).
- **Gymnase entier** : partout où se choisit un nombre de terrains (indisponibilités, événements,
  propositions des coachs, recherche de créneau), l’option occupe tous les terrains du gymnase ;
  une indisponibilité « gymnase entier » suit les changements de capacité.

### Modifié

- **Dépassement de capacité forcé** : l’événement est créé mais passe en « Conflit » (planning,
  accueil, fiche, onglet Conflits) jusqu’à ce qu’un administrateur ignore le conflit dans
  Administration > Conflits, ou que l’événement tienne de nouveau dans le gymnase ou soit annulé
  (migration 0047).
- **Notifications** : l’auteur d’une action de planning (modification, annulation, suppression,
  indisponibilité, conflit, capacité) n’en reçoit plus de notification ni d’e-mail ; les autres
  personnes concernées sont prévenues comme avant.

### Corrigé

- **« Tout marquer comme lu »** charge aussitôt les notifications suivantes.

## [0.8.0] - 2026-12-13

### Ajouté

- **Vérification en deux étapes par SMS**, obligatoire pour tous les comptes, administrateurs
  compris : après le mot de passe, un code à 6 chiffres envoyé par SMS est demandé à chaque
  connexion. Il est valable 10 minutes, avec 5 essais ; un nouveau code peut être demandé après
  30 secondes (10 SMS par heure et par compte au plus). Tant que le code n’est pas saisi, la
  session ne donne accès qu’à la vérification et à la déconnexion.
- **Numéro de mobile** : un compte qui n’en a pas encore, ancien ou nouveau, l’ajoute à sa
  connexion et le vérifie par un premier code avant d’accéder à l’application. Un même numéro peut
  servir à plusieurs comptes (parent d’un jeune joueur). Le profil affiche le numéro masqué.
- **Téléphone perdu ou changé** : un administrateur réinitialise le numéro depuis la fiche du
  compte (`DELETE /users/{id}/phone`) ; les sessions du compte sont fermées et un nouveau numéro
  est demandé à la connexion suivante.
- **Plusieurs compétitions par équipe** : une équipe peut avoir une source FFVB par compétition
  (championnat, coupe…) la même saison, jamais deux fois la même poule. Notre club > Résultats
  affiche un classement et ses matchs par compétition.
- **Accueil** : « Mes rendez-vous » (ses matchs et événements hors entraînements, et ses favoris)
  et « Rendez-vous du club » (matchs à domicile de toutes les sections dans les 14 prochains
  jours) remplacent « Prochains rendez-vous ». L’équipe organisatrice ouvre chaque ligne en gras ;
  les événements successifs d’une même équipe sont groupés, trois équipes nommées au plus.
- **Administration > FFVB > Sources** : une carte par équipe, dépliée d’un clic, ses sources
  titrées par leur compétition ; « Modifier » ouvre un onglet par compétition de l’équipe ;
  « Synchroniser » lance toutes les sources de l’équipe, « Tout synchroniser » celles du club.

### Modifié

- **Confidentialité** : la page mentionne le numéro de mobile, utilisé seulement pour les codes de
  connexion, et l’envoi des SMS parmi les prestataires techniques.
- **Contrat OpenAPI** (`backend/openapi.json`) régénéré, avec les routes des versions précédentes
  qui y manquaient.
- **Accueil** : les rendez-vous en tête, puis résultats et événements à risque côte à côte,
  puis « Quoi de neuf ? ».
- **Nouvelle source FFVB** : « Ajouter une source » ouvre un formulaire vide.
- **Documentation de l’API** : Swagger est servi à `/api/docs` (ReDoc à `/api/redoc`, contrat à
  `/api/openapi.json`) pour être joignable en production, où seul `/api` atteint l’API ; `/docs`
  et `/openapi.json` y redirigent.

### Déploiement

- Renseigner `LSOC_SMS_API_KEY` (clé d’application `sgw_…` de la passerelle) et, si besoin,
  `LSOC_SMS_URL` (par défaut `https://sms.lac-coloc.fr`). Sans clé, la production refuse de
  démarrer ; en développement, le texte du SMS est écrit dans le journal de l’API. La clé est
  à fournir à l’API, au worker et aux migrations, qui partagent la même configuration.
- Toutes les sessions sont fermées au déploiement : chacun se reconnecte avec un code SMS.

### Migrations

- `0044_sms_second_factor` : numéro des comptes, état de vérification des sessions et codes en
  attente.
- `0045_several_ffvb_sources` : une source FFVB par équipe, saison et poule (au lieu d’une par
  équipe et saison). Son retour en arrière échoue tant qu’une équipe a plusieurs sources la même
  saison.

## [0.7.6] - 2026-12-08

### Ajouté

- **Mise à jour automatique** : après un déploiement, les pages déjà ouvertes se rechargent seules
  au premier moment calme. Une saisie en cours les retient 5 minutes au plus sans activité, avec
  un bandeau « Mettre à jour ». Les pages ouvertes avant cette version doivent être rechargées
  une dernière fois.
- **Annulation d’un événement ou d’un match** dans les deux semaines : notification et e-mail aux
  référents, aux coachs et joueurs de l’équipe, aux inscrits et aux personnes qui le suivent, une
  fois par annulation. Annulé plus tôt, il est annoncé à l’équipe 14 jours avant ; rétabli, toute
  l’équipe l’apprend.
- **Événements à risque** : l’accueil liste les événements en conflit ou annulés des deux
  prochaines semaines, ceux de ses équipes pour un coach, tout le club pour un administrateur.
- **E-mails d’administration** : chaque administrateur choisit dans son profil les sujets reçus
  par e-mail ; tout reste visible dans l’application.
- **Licences** : une équipe choisie, un bouton ouvre tous ses PDF, que l’on parcourt avec des
  flèches ; les adhérents sans PDF sont listés.

### Modifié

- **Conflits** : les coachs de l’équipe sont aussi prévenus d’un conflit dans les deux semaines,
  jamais les joueurs.
- **Moins d’alertes entre administrateurs** : une modification, une annulation, un conflit levé ou
  un dépassement de capacité forcé par l’un d’eux n’est plus signalé aux autres. Ce qui reste à
  traiter (nouveau conflit, référent à réattribuer, doublon de compte) l’est toujours.

### Migrations

- `0042_admin_email_topics` et `0043_cancel_notified`. Les annulations déjà proches au moment du
  déploiement ne déclenchent aucun envoi.

## [0.7.5] - 2026-12-04

### Ajouté

- **Suppression d’une section ou d’une équipe** : elle emporte tout ce qui en dépend. Une section
  supprime ses équipes ; une équipe, ses sources FFVB et leurs matchs, les événements qu’elle seule
  organise (avec leur historique, leurs inscriptions et leurs questions), les rattachements de
  membres et les demandes de coach. Un événement partagé avec une autre section ou équipe est
  conservé sans elle ; les ouvertures aux inscriptions et places réservées qui la visaient sont
  retirées. Les comptes des membres sont conservés. La confirmation détaille ce qui sera supprimé
  (`GET /sections/{id}/deletion`, `GET /teams/{id}/deletion`).

### Modifié

- **Comptes sans licence** : ils se connectent et utilisent l’application normalement ; ils n’ont
  simplement pas de licence (plus de refus `license_required` ni de coupure de session).

## [0.7.4] - 2026-12-04

### Modifié

- **Planning, grilles semaine** : la grille occupe au moins 60 % de la hauteur de l’écran sur
  ordinateur et 90 % sur téléphone ; la hauteur d’une heure s’agrandit quand la plage horaire est
  courte (30 px au minimum).

## [0.7.3] - 2026-12-04

### Corrigé

- **Planning** : les cartes finissent à leur vraie heure de fin (un événement de 21:00 à 22:30 ne
  s’étire plus jusqu’à 23:00) ; seuls les événements de moins de 30 minutes sont agrandis.

## [0.7.2] - 2026-12-03

### Modifié

- **Planning, grilles semaine** : le planning du club et celui d’un gymnase partagent les mêmes
  mesures (heures, en-têtes, cartes) ; seuls les bandeaux libre, complet et excès distinguent le
  gymnase. La plage horaire suit les événements de la semaine : du début le plus tôt à la fin la
  plus tardive, en heures pleines (08:00 – 22:00 sans événement).
- **Planning sur téléphone** : la grille horaire s’affiche aussi sans gymnase choisi, quatre jours
  dans la largeur, à la place du bandeau des jours ; le jour choisi reste listé dessous.
- **Cartes du planning** : le titre prend la hauteur disponible et se tronque par « … », en
  gardant toujours visibles l’horaire et, d’un match, son début. Plus de badge FFVB ou Local :
  la couleur de la carte suffit (le nom lu par les lecteurs d’écran garde l’origine).
- **Liste du jour** : les équipes organisatrices remplacent les sections.
- **Matchs** : « Début: 19h30 » remplace « coup d’envoi » partout (planning, fiche, page invités,
  formulaire, historique, réglages FFVB et sources, export agenda, e-mails).

## [0.7.1] - 2026-12-03

### Modifié

- **Planning, gymnase choisi** : la grille semaine commence à 08:00 et tient en entier, sans
  défilement interne ; la molette et le doigt font défiler la page au-dessus du calendrier. La
  partie après minuit d’un événement est masquée de la grille et reste dans le détail du jour.
  Minuit s’affiche 00:00.
- **Capacité d’un gymnase** : un fin bandeau de couleur, sans texte, sur le bord gauche de chaque
  jour ; « N libres sur N », « Complet » et l’excès restent au survol et dans le détail du jour.
  Les indisponibilités passent en violet pour se distinguer du jaune « Complet ».
- **Cartes du planning** : le titre passe en premier et occupe toute la hauteur de la carte.
- **Planning sur téléphone, gymnase choisi** : quatre jours dans la largeur, le reste de la
  semaine défilant dans le calendrier, la colonne des heures restant visible.
- **Développement** : le serveur Vite écoute sur toutes les interfaces, accessible depuis le
  réseau local par l’adresse IP de la machine.
- **Quoi de neuf** : ajoute le planning sur mobile.

### Corrigé

- Une réservation tardive (hauteur minimale de 2 h) ne dépasse plus minuit dans la grille.

## [0.7.0] - 2026-12-03

### Modifié

- **Planning, gymnase choisi** : la semaine tient toujours dans la largeur, du téléphone au
  grand écran, sans défilement horizontal. Heures resserrées et textes réduits : la grille ne
  garde que les terrains libres, les titres et les horaires ; le détail du jour reste sous le
  calendrier. Sur téléphone, plus de boutons de jours ni de glissement : on choisit un jour par
  son en-tête ou sa colonne.
- **Résultats des équipes** : sous chaque classement, les matchs se répartissent en deux
  onglets, « Matchs à venir » (ouvert par défaut) et « Matchs joués », chacun avec son nombre de
  matchs.
- **Administration, utilisateurs** : « Gérer » ouvre le panneau du compte juste sous la carte de
  l’utilisateur, et en tête seulement s’il est masqué par les filtres.
- **Mot de passe** : le lien de réinitialisation reste valable 7 jours au lieu d’une heure,
  toujours à usage unique.
- **Session** : la reconnexion n’est demandée qu’après 30 jours sans activité
  (`LSOC_SESSION_IDLE_DAYS`, 7 auparavant).
- **Quoi de neuf** : ne garde que les gymnases dans le planning et les résultats par section.

## [0.6.0] - 2026-11-30

### Modifié

- **Planning, gymnases** : l’onglet « Planning des gymnases » disparaît. Choisir un gymnase dans
  le filtre Gymnase du planning du club affiche l’occupation de ses terrains, créneau par
  créneau, et ses indisponibilités, avec les filtres du planning ; changer de gymnase referme la
  fiche ouverte. Les anciennes adresses (`/app/gymnases`, `?onglet=gymnases`) gardent le
  gymnase choisi. La barre d’onglets n’apparaît plus quand il n’y a qu’un onglet.
- **Résultats des équipes** : une section à la fois, choisie en haut de la page (`?section=`),
  avec le classement et les matchs de chacune de ses équipes ; `?equipe=` ouvre la section de
  l’équipe et défile jusqu’à elle. Dans les matchs joués, le score suit la pastille Victoire ou
  Défaite.
- **Quoi de neuf** : repart des changements de la 0.6.0.

### Corrigé

- **Voir sur la FFVB** : le lien ouvre la poule complète, sans le paramètre `equipe` qui n’en
  montrait que les matchs de l’équipe du club.

## [0.5.6] - 2026-11-12

### Modifié

- **Planning, export vers l’agenda** : le fichier couvre toute la période d’aujourd’hui au
  prochain 31 août, avec les filtres en cours (section, équipe, gymnase ou extérieur,
  annulations, Mon planning), quelle que soit la semaine ou le mois affiché. Sans événement à
  exporter, la fenêtre le signale.

## [0.5.5] - 2026-11-12

### Modifié

- **Planning, bouton Exporter** : sur ordinateur, il se place dans l’en-tête, juste à gauche de
  « Nouvel événement » (ou de « Se connecter » pour les invités) ; sur téléphone, tout à droite
  de la navigation, après les vues Semaine et Mois.
- **En-têtes de page** : leurs boutons restent groupés côte à côte, à droite.

## [0.5.4] - 2026-11-12

### Ajouté

- **Planning, export vers l’agenda** : le bouton « Exporter » produit un fichier iCalendar
  (.ics) à ouvrir sur un téléphone ou à importer dans Google Agenda, Apple Calendrier ou
  Outlook. Une fenêtre prévient d’abord que la copie exportée ne sera pas tenue à jour. Un match
  sans heure est placé sur sa journée ; annulations et conflits sont signalés.

### Modifié

- **Conflits regroupés** : une capacité dépassée ou un gymnase indisponible ne compte plus
  qu’une fois pour les événements d’un même gymnase à 2 h d’intervalle au plus. Une carte par
  conflit présente chacun de ses événements avec ses actions ; « Ignorer » vaut pour tout le
  groupe, qui réapparaît si l’un de ses événements change. La pastille de l’onglet et l’accueil
  comptent les conflits regroupés.
- **Planning** : plus de mention du fuseau horaire ni de légendes FFVB et Local dans le
  calendrier, l’onglet Gymnases et les champs d’horaire.

## [0.5.3] - 2026-11-09

### Ajouté

- **Statut « Conflit »** : un événement dont le gymnase devient indisponible n’est plus annulé.
  Il passe en conflit, reste prévu et n’occupe plus ses terrains ; le conflit se lève seul si
  l’indisponibilité est supprimée ou réduite, ou si l’événement est déplacé. Seuls les
  administrateurs (renvoyés vers l’onglet Conflits) et les référents sont prévenus ; les
  membres ne le sont que d’une annulation réelle. Badge orange dans le planning, la fiche,
  l’onglet Conflits et les e-mails. Les annulations automatiques existantes deviennent des
  conflits.
- **Pastilles sans nombre** : sur Administration (conflit, source FFVB en erreur ou à
  configurer), sur Messagerie et sur ses onglets Conversations (question sans réponse) et
  Demandes (demande à décider), même une fois lues.
- **Planning, filtre Gymnase « À l’extérieur »** : seuls les événements hors des gymnases du
  club, adhérents comme invités.
- **Script `backend/test.sh`** : tests du backend sur une base PostgreSQL jetable, du montage au
  nettoyage.

### Modifié

- **Annulation** : réservée à une décision d’un administrateur ou d’un référent ; une
  synchronisation FFVB ne lève plus une annulation.

### Corrigé

- **Utilisateurs** : après l’enregistrement, la fiche affichait encore les anciennes
  informations.
- **Messagerie** : une conversation supprimée réapparaissait dès qu’un message était écrit dans
  une autre conversation.

## [0.5.2] - 2026-11-09

### Ajouté

- **Notifications** : une notification lue se remet en non lue avec « Marquer comme non lu ».
- **Conflits** : les événements annulés faute de gymnase y figurent, et les administrateurs sont
  prévenus de l’annulation.

## [0.5.1] - 2026-11-08

### Ajouté

- **Plateaux FFVB** : les matchs d’un même jour au même lieu forment un seul événement, à l’heure
  du premier match.
- **Notre club** : badges des équipes entraînées par chaque coach.
- **Demandes récurrentes** : avertissement des séances en conflit avec d’autres événements.
- **Recherche de créneau** : réservée aux administrateurs.

### Modifié

- **Changement de coach** : il ne déclenche plus de notifications sur les événements de l’équipe.
- **Sources FFVB** : pastille rouge pour une source indisponible.
- **Indisponibilités** : la consultation des disponibilités d’un gymnase est retirée de l’onglet.

### Corrigé

- **FFVB** : les matchs des poules en plateau ou sans horaire sont de nouveau récupérés ; les
  journées d’exemption sont ignorées.

## [0.5.0] - 2026-11-08

### Ajouté

- **Favoris** : suivre un événement pour en être prévenu.
- **Fiches** : Utilisateurs, Licences (numéro et PDF par licence) et Équipes.
- **Conflits ignorables** : un conflit ignoré reste masqué tant qu’il ne change pas.

### Modifié

- **Mon planning** : devient un filtre du Planning.
- **Conflits FFVB** : réunis dans l’onglet Conflits.
- **Équipes** : celles dont on est référent apparaissent en tête.
- **Administration** : pastilles des onglets FFVB et Conflits.

## [0.4.4] - 2026-11-07

### Ajouté

- **Onglet Conflits** : les événements à venir en conflit ou en erreur, avec la réactivation des
  matchs FFVB.
- **Application Contact** : demandes de contact, avec ou sans compte, suivies par les
  administrateurs.
- **Notifications dans le bandeau** : une cloche avec les dernières notifications, non lues en
  tête.

### Modifié

- **Planning et gymnases** : réunis dans l’application Planning.
- **Messagerie** : pastille des demandes.

## [0.4.3] - 2026-11-06

### Ajouté

- **Planning** : filtres et application Mes équipes.
- **Annulation** : un événement s’annule avec son motif.

### Modifié

- **Matchs FFVB** : peuvent occuper tout le gymnase ; un dépassement de capacité est signalé aux
  administrateurs sans refuser le match.

## [0.4.2] - 2026-11-05

### Ajouté

- **Places réservées** : par poste et par section.
- **Demandes d’inscription** : suivies dans la messagerie.

### Modifié

- **Pastilles** : mises à jour en temps réel.

## [0.4.1] - 2026-11-05

### Corrigé

- **Photos des entraîneurs** : elles étaient inutilisables.

## [0.4.0] - 2026-11-05

### Ajouté

- **Notre club, Résultats des équipes** : le classement FFVB de chaque équipe dotée d’une source,
  groupé par section, avec les points, les matchs joués, gagnés et perdus et la répartition des
  scores (3-0, 3-1, 3-2, 2-3, 1-3, 0-3). On passe d’une équipe à l’autre dans chaque section ;
  l’équipe du club est mise en avant. Le classement est relevé à chaque synchronisation de la
  source, une fois par jour et le soir des matchs. Sous le classement, les matchs de l’équipe :
  à venir avec la date, l’heure et le lieu, puis joués avec le score, le détail des sets et la
  victoire ou la défaite. Visible aussi des invités.
- **Photos des entraîneurs** : facultatives, ajoutées par le coach depuis son profil ou par un
  administrateur à la création d’un compte coach. Stockées sur le S3, elles sont présentées dans
  les dirigeants de Notre club, invités compris. Retirer le rôle coach ou supprimer le compte
  efface la photo.
- **Accueil, résultats des matchs** : un bouton « Voir le tableau » dans chaque carte mène
  directement au tableau de Notre club, sur la section ou l’équipe concernée.

### Modifié

- **Planning, Mes demandes d’événements** : seules les 5 dernières demandes sont affichées.
- **Accueil, résultats des matchs** : le nom de l’équipe du club s’affiche en tête de chaque
  résultat, en gras et en plus grand.
- **Accueil** : l’encart « Informations du club » devient « Quoi de neuf ? », qui présente
  simplement les nouveautés de la version, adhérents comme invités.

### Corrigé

- **FFVB, poules à nombre impair d’équipes** : la journée où l’équipe du club est exempte
  (adversaire « xxxxx », sans date) faisait rejeter toute la page ; plus aucun match de la
  source n’était importé. Elle est désormais ignorée.
- **FFVB, choix de l’équipe d’une source** : une équipe sans set perdu (coefficient « MAX »)
  n’est plus proposée sous le nom « MAX ».

## [0.2.0] - 2026-10-29

### Ajouté

- **Notre club en onglets** : « Infos du club », « Nos équipes » et « Inscriptions ». « Nos
  équipes » reprend la présentation des sections et des équipes ; les liens existants vers une
  section ou une équipe y mènent toujours.
- **Infos du club, Dirigeants** : trombinoscope du président ou de la présidente, du
  vice-président ou de la vice-présidente et des entraîneurs, avec le prénom et toutes les
  fonctions de chacun. Sans photo, un emplacement vide l’annonce. Visible aussi des invités, qui
  n’en voient que le prénom et les fonctions.
- **Inscriptions** : inscription en ligne sur myFFvolley, cotisations par catégorie et
  modalités de paiement.
- **Rôles Président(e) et Vice-président(e)** : titres sans droit particulier, tenus chacun par
  une seule personne. L’administration les accorde au sexe du compte.
- **E-mails** : un bouton ouvre l’application sur l’écran où l’e-mail se traite (événement,
  demande à examiner, message…), après connexion s’il le faut.

### Modifié

- **E-mails** : mise en page aux couleurs du club, en HTML avec une version texte. Tout e-mail
  lié à un événement en donne la fiche : date, horaire, lieu, type, équipes, référents.
- **E-mails de modification** : l’événement avant et après, les informations changées
  surlignées, avec l’auteur de la modification. Une modification de série donne le nombre
  d’occurrences concernées et le détail de la première.
- **E-mails groupés** : chaque notification y est détaillée, avec son propre lien, au lieu d’une
  liste de titres.
- **Demandes** : l’application Inscriptions s’appelle désormais Demandes.
- **Notre club** : SM1 s’entraîne le mercredi au gymnase Ambroise Paré et le vendredi à la salle
  polyvalente Henri Dunant.

## [0.1.2] - 2026-10-23

### Ajouté

- **Notre club** : pages des sections Séniors féminins, Jeunes féminins et Jeunes masculins, et
  présentations des équipes SF1, SF2, SM2 et M18 F1 avec leurs entraînements. Les photos des
  équipes illustrent leurs pages et celles de leur section.
- **Notre club** : chaque section et chaque équipe créée dans l’administration a d’elle-même sa
  page « En cours de rédaction », en attendant sa présentation. Toutes les équipes d’une section
  s’ouvrent ainsi depuis ses cartes « Nos équipes ».
- **Notre club** : chaque page de section se termine par « Nous rejoindre », qui invite à
  contacter le club pour une séance d’essai.

### Modifié

- **Notre club** : les onglets suivent l’ordre Séniors féminins, Séniors masculins, Jeunes
  féminins, Jeunes masculins, Loisirs. Les photos s’affichent entières, sans être recadrées.

## [0.1.1] - 2026-10-22

### Modifié

- **Calendriers** (planning, mon planning, gymnases) : un clic n’importe où dans la case d’un
  jour (vue mois) ou dans sa colonne (vue semaine) sélectionne ce jour, et plus seulement sur sa
  date. Un clic sur un événement l’ouvre et sélectionne son jour au passage.

## [0.1.0] - 2026-10-22

### Ajouté

- **Planning** : en vue semaine, un clic sur un jour le sélectionne et affiche ses événements
  sous le calendrier, comme en vue mois. « Nouvel événement » propose ce jour par défaut.
- **Planning sur téléphone** : un bandeau des sept jours tient en largeur et la liste du jour
  choisi remplace la grille horaire ; plus de défilement dans le planning. Navigation, légende
  et vue mois sont plus compactes sur petit écran.
- **Messagerie** : chacun peut supprimer une conversation de sa messagerie. Elle reste visible
  pour les autres participants et réapparaît si un nouveau message y est écrit.
- **Synchronisation FFVB** : les référents de l’équipe et les administrateurs sont prévenus des
  matchs ajoutés.

### Modifié

- **Notifications groupées** : les alertes d’une même opération (matchs ajoutés, gymnases FFVB à
  associer, matchs absents, dépassements de capacité, référents à réattribuer) forment une seule
  notification par compte, avec un décompte et le détail. Une synchronisation FFVB les réunit
  sous « Calendrier FFVB {équipe} ». Modifications, annulations, suppressions et demandes à
  valider restent unitaires.
- **E-mails groupés** : un e-mail de notification attend quelques minutes, puis tous ceux de
  même catégorie (capacité dépassée, annulations, demandes…) partent en un seul message
  (« 3 événements ont une capacité dépassée »). Le détail reste dans l’application.
- **Sources FFVB** : supprimer une source supprime définitivement tous les matchs importés
  depuis elle, passés comme à venir, avec leur historique, suivis et inscriptions. Les personnes
  concernées sont prévenues. L’option d’annulation des matchs à venir disparaît.
- **Référents** : seuls les coachs et les administrateurs peuvent être désignés référents d’une
  équipe ou d’un événement. Un coach rattaché à une équipe en devient référent ; retirer ce
  rattachement le retire des référents de l’équipe et de ses événements.
- **Notre club** : créneau du samedi 12 h – 14 h pour Loisirs compétition et présentation de
  l’équipe SM1.

### Corrigé

- Une demande d’événement ne peut plus être acceptée quand son auteur a perdu son rôle de coach
  ou son rattachement à l’équipe ; elle peut toujours être refusée.
- Tests unitaires qui échouaient au hasard quand la suite complète tournait : ils attendent
  désormais la fin du chargement.

### Mise à jour

- Appliquer les migrations `0028_email_categories` et `0029_hidden_threads`
  (`alembic upgrade head`) avant de redémarrer l’API et le worker.
- Nouveau réglage `LSOC_EMAIL_GROUP_MINUTES` : délai de regroupement des e-mails de
  notification, 10 minutes par défaut ; 0 les envoie sans délai.
- Le paramètre `cancel_upcoming` de `DELETE /ffvb/sources/{id}` est retiré.

## [0.0.3] - 2026-10-21

### Corrigé

- Régressions de l’interface : la déconnexion depuis une page réservée ramène à l’accueil.

## [0.0.2] - 2026-10-21

### Ajouté

- Informations générales sur le club, en remplacement de Clubeo.

## [0.0.1] - 2026-10-20

Première version en production.

[0.8.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.6...v0.8.0
[0.7.6]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.5...v0.7.6
[0.7.5]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.4...v0.7.5
[0.7.4]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.3...v0.7.4
[0.7.3]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.2...v0.7.3
[0.7.2]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.8...v0.6.0
[0.5.6]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.5...v0.5.6
[0.5.5]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.4...v0.5.5
[0.5.4]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.3...v0.5.4
[0.5.3]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.4.4...v0.5.0
[0.4.4]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.2.0...v0.4.0
[0.2.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.0.3...v0.1.0
[0.0.3]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.0.2...v0.0.3
[0.0.2]: https://github.com/LittleEngineerTT/LSOC_Management_App/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/LittleEngineerTT/LSOC_Management_App/tree/v0.0.1
