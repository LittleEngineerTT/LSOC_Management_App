from datetime import timedelta

from conftest import add_user, login
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_events import payload, setup_planning

from app.core.security import now
from app.persistence.database import SessionFactory
from app.persistence.models import Assignment, EmailJob, Event, Notification, User


def notices(user: str, kind: str = "event_cancelled") -> list[str]:
    with SessionFactory() as db:
        return list(
            db.scalars(
                select(Notification.title).where(
                    Notification.user_id == user, Notification.kind == kind
                )
            )
        )


def mails(user: str, category: str = "cancelled") -> int:
    with SessionFactory() as db:
        return len(
            list(
                db.scalars(
                    select(EmailJob.id).where(
                        EmailJob.user_id == user, EmailJob.category == category
                    )
                )
            )
        )


def team_setup(admin: TestClient) -> tuple[str, str, str]:
    """Équipe avec un coach et un joueur ; `outsider` joue dans une autre équipe de la section."""
    section, gym = setup_planning(admin)
    team = admin.post("/api/v1/teams", json={"name": "Loisir 1", "section_id": section}).json()[
        "id"
    ]
    other = admin.post("/api/v1/teams", json={"name": "Loisir 2", "section_id": section}).json()[
        "id"
    ]
    add_user("referent", ["member", "coach"])
    add_user("coach1", ["member", "coach"])
    add_user("player")
    add_user("outsider")
    with SessionFactory.begin() as db:
        for user, target, kind in (
            ("coach1", team, "coach"),
            ("player", team, "player"),
            ("outsider", other, "player"),
        ):
            db.add(Assignment(user_id=user, team_id=target, kind=kind))
    return section, gym, team


def body(section: str, gym: str, days: float, **values: object) -> dict[str, object]:
    start = now() + timedelta(days=days)
    return (
        payload(
            section,
            gym,
            start=start.isoformat(),
            end=(start + timedelta(hours=2)).isoformat(),
            courts=1,
            referent="referent",
        )
        | values
    )


def cancel(client: TestClient, event: str) -> None:
    version = client.get(f"/api/v1/events/{event}").json()["version"]
    response = client.post(f"/api/v1/events/{event}/cancellation", json={"base_version": version})
    assert response.status_code == 200, response.text


def reopen(client: TestClient, event: str) -> None:
    version = client.get(f"/api/v1/events/{event}").json()["version"]
    response = client.delete(
        f"/api/v1/events/{event}/cancellation", params={"base_version": version}
    )
    assert response.status_code == 200, response.text


def test_a_near_cancellation_tells_the_team_once_and_again_after_a_reopening(
    admin: TestClient,
) -> None:
    section, gym, team = team_setup(admin)
    event = admin.post(
        "/api/v1/events", json=body(section, gym, 13, team_ids=[team], kind="match")
    ).json()["id"]
    cancel(admin, event)
    for user in ("referent", "coach1", "player"):
        assert len(notices(user)) == 1 and notices(user)[0].startswith(
            "Match annulé : Entraînement du "
        )
        assert mails(user) == 1
    assert (notices("outsider"), mails("outsider")) == ([], 0)
    # L’auteur d’une action de planning n’en est pas prévenu.
    assert (notices("admin"), mails("admin")) == ([], 0)
    # Modifier l’événement annulé ne renvoie pas l’annulation.
    version = admin.get(f"/api/v1/events/{event}").json()["version"]
    assert (
        admin.patch(
            f"/api/v1/events/{event}",
            json={"base_version": version, "changes": {"title": "Séance"}},
        ).status_code
        == 200
    )
    assert (len(notices("player")), mails("player")) == (1, 1)
    # Rétabli : l’e-mail en attente est retiré ; celui déjà parti (coach) reste.
    with SessionFactory.begin() as db:
        for job in db.scalars(select(EmailJob).where(EmailJob.user_id == "coach1")):
            job.sent_at = now()
    reopen(admin, event)
    assert (mails("player"), mails("coach1")) == (0, 1)
    # Toute l’équipe apprend qu’il a lieu ; par e-mail si celui d’annulation était parti.
    for user, sent in (("player", 0), ("coach1", 1)):
        assert len(notices(user, "event_reopened")) == 1 and mails(user, "reopened") == sent
    assert notices("outsider", "event_reopened") == []
    cancel(admin, event)
    assert (len(notices("player")), mails("player")) == (2, 1)
    assert (len(notices("coach1")), mails("coach1"), mails("coach1", "reopened")) == (2, 2, 0)


def test_only_the_next_two_weeks_count_and_preferences_apply(admin: TestClient) -> None:
    section, gym, team = team_setup(admin)
    for days in (15, -1):
        cancel(
            admin,
            admin.post("/api/v1/events", json=body(section, gym, days, team_ids=[team])).json()[
                "id"
            ],
        )
    assert notices("player") == notices("referent") == []
    with SessionFactory.begin() as db:
        db.get_one(User, "player").followed_email = False
    # Sans équipe organisatrice : toute la section. Annulation par modification, par le référent.
    event = admin.post("/api/v1/events", json=body(section, gym, 3, direct_edit=True)).json()
    response = login("referent").patch(
        f"/api/v1/events/{event['id']}",
        json={"base_version": event["version"], "changes": {"cancelled": True}},
    )
    assert response.status_code == 200, response.text
    assert (len(notices("player")), mails("player")) == (1, 0)
    assert (len(notices("outsider")), mails("outsider")) == (1, 1)
    # L’auteur de l’annulation n’en est pas prévenu.
    assert (notices("referent"), mails("referent")) == ([], 0)
    # Annulé par un coach : l’administrateur est prévenu.
    assert mails("admin") == 1


def test_a_cancelled_series_announces_each_near_occurrence(admin: TestClient) -> None:
    section, gym, team = team_setup(admin)
    until = (now() + timedelta(days=30)).date().isoformat()
    created = admin.post(
        "/api/v1/series", json={"event": body(section, gym, 2, team_ids=[team]), "until": until}
    )
    assert created.status_code == 201, created.text
    first = created.json()[0]
    response = admin.patch(
        f"/api/v1/series/{first['series_id']}",
        json={
            "from_event_id": first["id"],
            "base_version": first["version"],
            "changes": {"cancelled": True},
        },
    )
    assert response.status_code == 200, response.text
    # Dans 2 et 9 jours ; les suivantes sont trop lointaines.
    assert (len(notices("player")), mails("player")) == (2, 2)


def test_a_near_conflict_tells_coaches_and_admins_but_not_players(admin: TestClient) -> None:
    section, gym, team = team_setup(admin)

    def conflicts(user: str) -> int:
        with SessionFactory() as db:
            return len(
                list(
                    db.scalars(
                        select(Notification.id).where(
                            Notification.user_id == user,
                            Notification.title.startswith("Événement en conflit"),
                        )
                    )
                )
            )

    add_user("admin2", ["member", "admin"])
    block = {
        "title": "Travaux",
        "gymnasium_id": gym,
        "courts": 3,
        "starts_at": (now() + timedelta(days=2)).isoformat(),
        "ends_at": (now() + timedelta(days=4)).isoformat(),
    }
    assert (
        admin.post("/api/v1/events", json=body(section, gym, 3, team_ids=[team])).status_code == 201
    )
    for expected in (1, 2):
        # Levé puis de nouveau en conflit : nouvelle alerte.
        created = admin.post("/api/v1/availability-blocks", json=block)
        assert created.status_code == 201, created.text
        # L’administrateur qui pose l’indisponibilité n’est pas prévenu de son propre geste.
        users = ("admin", "admin2", "referent", "coach1", "player", "outsider")
        assert [conflicts(user) for user in users] == [0, expected, expected, expected, 0, 0]
        assert (
            admin.delete(f"/api/v1/availability-blocks/{created.json()['id']}").status_code == 204
        )


def test_an_early_cancellation_is_announced_once_two_weeks_before(admin: TestClient) -> None:
    from app.jobs.worker import announce

    section, gym, team = team_setup(admin)
    event = admin.post("/api/v1/events", json=body(section, gym, 20, team_ids=[team])).json()["id"]
    cancel(admin, event)
    announce()
    assert notices("player") == []
    # Le temps passe : l’événement a lieu dans 13 jours.
    with SessionFactory.begin() as db:
        value = db.get_one(Event, event)
        value.starts_at, value.ends_at = (
            now() + timedelta(days=13),
            now() + timedelta(days=13, hours=2),
        )
    announce()
    announce()
    assert (len(notices("player")), mails("player")) == (1, 1)
    reopen(admin, event)
    announce()
    cancel(admin, event)
    announce()
    assert len(notices("player")) == 2


def test_an_event_reopened_in_conflict_is_announced_once_the_conflict_is_lifted(
    admin: TestClient,
) -> None:
    section, gym, team = team_setup(admin)
    event = admin.post("/api/v1/events", json=body(section, gym, 3, team_ids=[team])).json()["id"]
    cancel(admin, event)
    block = {
        "title": "Travaux",
        "gymnasium_id": gym,
        "courts": 3,
        "starts_at": (now() + timedelta(days=2)).isoformat(),
        "ends_at": (now() + timedelta(days=4)).isoformat(),
    }
    created = admin.post("/api/v1/availability-blocks", json=block)
    assert created.status_code == 201, created.text
    reopen(admin, event)
    assert admin.get(f"/api/v1/events/{event}").json()["conflict"] is True
    assert notices("player", "event_reopened") == []
    assert admin.delete(f"/api/v1/availability-blocks/{created.json()['id']}").status_code == 204
    assert len(notices("player", "event_reopened")) == 1


def test_the_author_of_a_planning_change_is_never_notified_of_it(admin: TestClient) -> None:
    section, gym, team = team_setup(admin)
    event = admin.post(
        "/api/v1/events", json=body(section, gym, 3, team_ids=[team], referent_ids=["admin"])
    ).json()
    add_user("follower")
    for client in (admin, login("follower")):
        assert client.post(f"/api/v1/events/{event['id']}/follow").status_code == 201
    changed = admin.patch(
        f"/api/v1/events/{event['id']}",
        json={"base_version": event["version"], "changes": {"title": "Séance déplacée"}},
    )
    assert changed.status_code == 200, changed.text
    cancel(admin, event["id"])
    # Suivi, référent et auteur : aucune alerte pour ses propres gestes ; les autres sont prévenus.
    assert notices("admin", "event_changed") == notices("admin") == []
    assert notices("follower", "event_changed") == ["Événement modifié : Séance déplacée"]
    assert len(notices("follower")) == 1
