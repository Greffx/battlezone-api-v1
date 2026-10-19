"""
@module e2e.e2e_support

Shared helpers for the end-to-end tests that need a live database.

The pipeline runs `test-e2e` on a runner with no Postgres, so a test that
touches the database has to skip there instead of failing. Everything in here
exists to make that decision once and to give each test a clean slate.
"""

import os
from datetime import timedelta
from typing import Optional

import psycopg2

from application.services.security_service import SecurityService
from utils import datetime_utils
from utils.sql_db_utils import DbUtils

# Accounts seeded in the development database. The e2e tests read and write
# through them instead of creating accounts, because signing up sends an email
# and the point here is the tournament flow, not onboarding.
ORGANIZER_EMAIL = "battlezonetcgoficial@gmail.com"
PLAYER_EMAIL = "jogador@example.com"

TOKEN_SECONDS = 3600


def database_available() -> bool:
    """Whether a Postgres answering on the configured address exists.

    Returns:
        bool: True when a connection opens and closes cleanly
    """
    try:
        connection = psycopg2.connect(
            host=os.getenv("DB_HOST", "localhost"),
            port=os.getenv("DB_PORT", "5432"),
            dbname=os.getenv("DB_NAME", "battlezonedb"),
            user=os.getenv("DB_USER", "postgres"),
            password=os.getenv("DB_PASSWORD", "1234"),
            connect_timeout=3,
        )
    except psycopg2.Error:
        return False

    connection.close()

    return True


def auth_header(email: str) -> dict:
    """Mint a bearer header for an account without going through the password.

    The password of the seeded organizer is not something the suite should
    know, and a login round trip would only test the login route again.

    Args:
        email (str): account the token belongs to
    Returns:
        dict: header ready to hand to the test client
    """
    token = SecurityService.create_json_web_token(email, TOKEN_SECONDS)

    return {"Authorization": f"Bearer {token}"}


def active_company_id() -> Optional[int]:
    """Id of an active company of the seeded organizer.

    Returns:
        Optional[int]: company id, or None when the organizer has none
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT c.id
                FROM company c
                JOIN organizer o ON o.id = c.organizer_id
                JOIN users u ON u.id = o.user_id
                WHERE u.email = %(email)s AND c.active = TRUE
                ORDER BY c.id
                LIMIT 1
                """,
                {"email": ORGANIZER_EMAIL},
            )
            row = cur.fetchone()

            return row["id"] if row else None
    finally:
        connection.close()


def tournament_payload(company_id: int, **overrides) -> dict:
    """Body of a tournament that starts far enough ahead to stay open.

    Dates are relative to the application clock, so the tournament is always
    in the future no matter when the suite runs.

    Args:
        company_id (int): company the tournament belongs to
        **overrides: fields to replace in the body
    Returns:
        dict: body for POST /organizers/me/tournaments
    """
    now = datetime_utils.now()
    body = {
        "companyId": company_id,
        "name": "E2E - torneio de teste",
        "description": "Criado por teste automatizado.",
        "game": "magic",
        "category": "cup",
        "structure": "swiss",
        "rounds": 3,
        "maxPlayers": 8,
        "entryFee": 1000,
        "allowsWaitlist": True,
        "startsAt": (now + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S"),
        "endsAt": (now + timedelta(days=30, hours=6)).strftime("%Y-%m-%dT%H:%M:%S"),
        "registrationClosesAt": (now + timedelta(days=29)).strftime("%Y-%m-%dT%H:%M:%S"),
    }
    body.update(overrides)

    return body


def purge_tournament(tournament_id: int) -> None:
    """Remove a tournament and everything hanging off it.

    The API only cancels a tournament, which is right for the product and
    wrong for a test suite: run after run the development database would fill
    up with cancelled leftovers. Deleting straight through SQL keeps the
    database the way the test found it.

    Args:
        tournament_id (int): tournament created by the test
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM registration WHERE tournament_id = %(id)s",
                {"id": tournament_id},
            )
            cur.execute(
                "DELETE FROM tournament WHERE id = %(id)s",
                {"id": tournament_id},
            )
            connection.commit()
    finally:
        connection.close()


def purge_player_registrations(tournament_id: int) -> None:
    """Wipe the registrations of a tournament, leaving the tournament itself.

    Cancelling through the API keeps the row as `cancelled`, which is right
    for the product and useless between tests: the next one would start with
    a registration already there. Deleting gives each test a clean slate.

    Args:
        tournament_id (int): tournament whose registrations go away
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM registration WHERE tournament_id = %(id)s",
                {"id": tournament_id},
            )
            connection.commit()
    finally:
        connection.close()


def shift_tournament_dates(
    tournament_id: int,
    starts_at: str,
    ends_at: str,
    registration_closes_at: str,
) -> None:
    """Move a tournament's dates straight in the database.

    The API refuses to create a tournament that already started, and refuses
    to publish one whose deadline has passed — both correct, and both in the
    way of testing what the listing does with such a tournament. Creating a
    valid one and then moving its dates is the only way to reach those states
    without weakening the rules.

    Args:
        tournament_id (int): tournament to move
        starts_at (str): new start, naive local time
        ends_at (str): new end, naive local time
        registration_closes_at (str): new deadline, naive local time
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE tournament
                SET starts_at = %(starts_at)s,
                    ends_at = %(ends_at)s,
                    registration_closes_at = %(closes)s
                WHERE id = %(id)s
                """,
                {
                    "id": tournament_id,
                    "starts_at": starts_at,
                    "ends_at": ends_at,
                    "closes": registration_closes_at,
                },
            )
            connection.commit()
    finally:
        connection.close()
