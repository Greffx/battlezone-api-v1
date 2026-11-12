"""
@module e2e.e2e_support

Shared helpers for the end-to-end tests that need a live database.

The pipeline runs `test-e2e` on a runner with no Postgres, so a test that
touches the database has to skip there instead of failing. Everything in here
exists to make that decision once and to give each test a clean slate.
"""

import base64
import hashlib
import hmac
import os
import threading
import unittest
from datetime import datetime, timedelta
from typing import Optional
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy
import psycopg2
import requests
from fastapi.testclient import TestClient
from psycopg2 import errors
from httpx import Response

from application.domain.enums.card_game import CardGame
from application.domain.models.deck_rules import default_card_format
from application.domain.models.payment_account import PaymentAccount
from application.services.security_service import SecurityService
from infrastructure.clients.mercado_pago_client import MercadoPagoClient
from infrastructure.repositories.company_payment_accounts_repository import (
    CompanyPaymentAccountsRepository,
)
from infrastructure.repositories.tournaments_repository import TournamentsRepository
from main import app
from utils import datetime_utils
from utils.config import ApiConfig
from utils.sql_db_utils import DbUtils

# Accounts seeded in the development database. The e2e tests read and write
# through them instead of creating accounts, because signing up sends an email
# and the point here is the tournament flow, not onboarding.
ORGANIZER_EMAIL = "battlezonetcgoficial@gmail.com"
PLAYER_EMAIL = "jogador@example.com"

TOKEN_SECONDS = 3600

# How the date columns of this schema are written: naive local time, no zone.
# One spelling, because a tournament whose dates were formatted some other way
# is refused by the API for reasons that have nothing to do with the test.
STAMP = "%Y-%m-%dT%H:%M:%S"

# The reason every suite that writes a tournament skips on a database that was
# never seeded. No route creates a store without a subscription, so this is a
# state of the environment and not a broken expectation.
NO_ACTIVE_COMPANY = "the seeded organizer has no active company"


def plain_image(extension: str = ".png", width: int = 64, height: int = 64) -> bytes:
    """A plain grey picture that decodes, for the uploads: the moderation reads the bytes.

    Made here, so no real photo is kept in the repository. A png is written with the compression
    the moderation writes it with (9), so what an upload serves back is byte for byte what was sent.

    Args:
        extension (str): `.png`, `.jpg` or `.webp`
        width (int): width in pixels
        height (int): height in pixels
    Returns:
        bytes: the encoded file
    """
    parameters = [cv2.IMWRITE_PNG_COMPRESSION, 6] if extension == ".png" else []
    grey = numpy.full((height, width, 3), 128, numpy.uint8)
    _, encoded = cv2.imencode(extension, grey, parameters)

    return encoded.tobytes()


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
    except Exception:  # pylint: disable=broad-exception-caught
        # Deliberately broad: the answer here is binary, and anything that
        # stops a connection from opening means "no database, skip the
        # suite". Catching only psycopg2.Error is not enough — on a Windows
        # in Portuguese libpq returns "conexao recusada" in cp1252 and the
        # driver raises UnicodeDecodeError, which escapes and breaks
        # collection of every e2e module instead of skipping them.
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
    token = SecurityService.create_json_web_token(email, TOKEN_SECONDS, user_id=_user_id(email))

    return {"Authorization": f"Bearer {token}"}


def _user_id(email: str) -> Optional[int]:
    """Id of the account with this email: a session token names the account, not only the email.

    Args:
        email (str): account email
    Returns:
        Optional[int]: id, or None when there is no such account (the token then opens nothing)
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %(email)s", {"email": email})
            row = cur.fetchone()

            return row["id"] if row else None
    finally:
        connection.close()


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
        "startsAt": stamp(now + timedelta(days=30)),
        "endsAt": stamp(now + timedelta(days=30, hours=6)),
        "registrationClosesAt": stamp(now + timedelta(days=29)),
    }
    body.update(overrides)
    # The format of the game asked for, unless the test names one.
    body.setdefault("cardFormat", default_card_format(CardGame(body["game"])).value)

    return body


def table_exists(table: str) -> bool:
    """Whether a table is in the database this suite is pointed at.

    The development database is not migrated by the suite, so a feature whose
    changeSet has not been applied yet has to be skipped rather than fail: a
    missing table is a state of the environment, not a broken expectation.
    Asked per table instead of per migration, because what a test needs is the
    table and not the bookkeeping row that says it was created.

    Args:
        table (str): table name, unqualified
    Returns:
        bool: True when the table is there
    """
    if not database_available():
        return False

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT to_regclass(%(table)s) AS found", {"table": table})

            return cur.fetchone()["found"] is not None
    finally:
        connection.close()


def purge_account(email: str) -> None:
    """Remove an account created by a test, profiles and all.

    Signing up is the one flow that cannot borrow a seeded account: what it
    writes is the account itself. The rows have to go again, or every run
    would leave another account behind and the next one would be refused the
    email it already reserved.

    Args:
        email (str): email the test signed up with
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                DELETE FROM player
                WHERE user_id IN (SELECT id FROM users WHERE email = %(email)s)
                """,
                {"email": email},
            )
            cur.execute(
                """
                DELETE FROM organizer
                WHERE user_id IN (SELECT id FROM users WHERE email = %(email)s)
                """,
                {"email": email},
            )
            cur.execute(
                "DELETE FROM users WHERE email = %(email)s", {"email": email}
            )
            connection.commit()
    finally:
        connection.close()


def purge_store_credit(
    *, tournament_id: Optional[int] = None, entry_ids: Optional[list[int]] = None
) -> None:
    """Delete the store credit movements a test caused, and only those.

    Movements are never deleted by the product — the balance is their sum, so
    deleting one is rewriting history — which is exactly why a test has to
    clean up after itself here. By tournament or by id, never by player: the
    development database is shared, and wiping the statement of a store is not
    this suite's business. A no-op when the table is not there yet.

    Args:
        tournament_id (Optional[int]): remove the movements of this tournament
        entry_ids (Optional[list[int]]): remove these movements by id
    """
    if not table_exists("store_credit_entry"):
        return

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            if tournament_id is not None:
                cur.execute(
                    "DELETE FROM store_credit_entry WHERE tournament_id = %(id)s",
                    {"id": tournament_id},
                )

            if entry_ids:
                cur.execute(
                    "DELETE FROM store_credit_entry WHERE id = ANY(%(ids)s)",
                    {"ids": list(entry_ids)},
                )
            connection.commit()
    finally:
        connection.close()


def store_credit_balance(company_id: int, player_id: int) -> int:
    """Balance of a player at a store, summed straight from the movements.

    Read through SQL and not through the API, so the assertion about what the
    endpoint answers is not checked against the endpoint itself.

    Args:
        company_id (int): store that owes the credit
        player_id (int): player holding it
    Returns:
        int: balance in cents
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(SUM(amount_cents), 0) AS balance_cents
                FROM store_credit_entry
                WHERE company_id = %(company_id)s AND player_id = %(player_id)s
                """,
                {"company_id": company_id, "player_id": player_id},
            )

            return cur.fetchone()["balance_cents"]
    finally:
        connection.close()


def _has_table(cur, table: str) -> bool:
    """Whether a table is in the database, asked on a cursor already open.

    table_exists opens connections of its own; a purge must not need them.

    Args:
        cur: open cursor
        table (str): table name, unqualified
    Returns:
        bool: True when the table is there
    """
    cur.execute("SELECT to_regclass(%(table)s) AS found", {"table": table})

    return cur.fetchone()["found"] is not None


def _purge_decklists(cur, tournament_id: int) -> None:
    """Delete the decklists of a tournament, which hold its registrations by a foreign key.

    Skipped on a database without changeSet 036, where there is nothing to delete.

    Args:
        cur: open cursor of the purge
        tournament_id (int): tournament whose decklists go away
    """
    if not _has_table(cur, "decklist"):
        return

    cur.execute(
        """
        DELETE FROM decklist
        WHERE registration_id IN (
            SELECT id FROM registration WHERE tournament_id = %(id)s
        )
        """,
        {"id": tournament_id},
    )


def _purge_notifications(cur, tournament_id: int) -> None:
    """Delete the notifications about one tournament: confirmations and open seats.

    They hold no foreign key, so nothing forces them out, and every run used to
    leave them behind pointing at a tournament already deleted. Matched by
    equality on the exact link the service writes, never by a pattern: a
    `LIKE` would reach the notifications of other tournaments.

    Args:
        cur: open cursor of the purge
        tournament_id (int): tournament whose notifications go away
    """
    cur.execute(
        "DELETE FROM notification WHERE link = ANY(%(links)s)",
        {"links": [f"/tournaments/{tournament_id}", f"/campeonatos/{tournament_id}"]},
    )
    # The refund of a cancelled tournament links to the registrations of the player, not to
    # the tournament: it is found by its type, its link and the name of the tournament in the
    # sentence, for the players who were in it. Compared by equality, never by a pattern.
    cur.execute(
        """
        DELETE FROM notification n
        USING tournament t
        WHERE t.id = %(id)s
          AND n.type = 'payment_refunded'
          AND n.link = '/minhas-inscricoes'
          AND left(n.body, length('Seu pagamento em ' || t.name || ' foi devolvido.'))
              = 'Seu pagamento em ' || t.name || ' foi devolvido.'
          AND n.user_id IN (
              SELECT p.user_id
              FROM registration r
              JOIN player p ON p.id = r.player_id
              WHERE r.tournament_id = t.id
          )
        """,
        {"id": tournament_id},
    )


def purge_tournament(tournament_id: int, *, connection=None) -> None:
    """Remove a tournament and everything hanging off it.

    The API only cancels a tournament, which is right for the product and
    wrong for a test suite: run after run the development database would fill
    up with cancelled leftovers. Deleting straight through SQL keeps the
    database the way the test found it.

    Every delete runs on one connection, and a failure raises: a purge that
    could not connect leaves the tournament behind, and that has to be loud.

    Args:
        tournament_id (int): tournament created by the test
        connection: connection to purge on, kept open; None opens one and
            closes it. A suite that runs out of connections hands one it
            opened before it started.
    """
    owned = connection is None
    connection = connection or DbUtils.connect()

    try:
        with connection.cursor() as cur:
            # The movements go first: store_credit_entry points at the
            # tournament, so a cashback row would hold the deletes below.
            if _has_table(cur, "store_credit_entry"):
                cur.execute(
                    "DELETE FROM store_credit_entry WHERE tournament_id = %(id)s",
                    {"id": tournament_id},
                )

            _purge_decklists(cur, tournament_id)
            _purge_notifications(cur, tournament_id)
            cur.execute(
                "DELETE FROM registration WHERE tournament_id = %(id)s",
                {"id": tournament_id},
            )
            # The prizes point at the tournament as well, and a tournament
            # created with a credit prize cannot be deleted while they are
            # there.
            cur.execute(
                "DELETE FROM tournament_prize WHERE tournament_id = %(id)s",
                {"id": tournament_id},
            )
            cur.execute(
                "DELETE FROM tournament WHERE id = %(id)s",
                {"id": tournament_id},
            )
            connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        if owned:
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
            _purge_decklists(cur, tournament_id)
            _purge_notifications(cur, tournament_id)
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


def player_totals(email: str) -> Optional[dict]:
    """Score, wins and coin balance of the player behind an account.

    No route answers all three at once without a token, and what closing a
    tournament does to these three numbers is the whole point of the suite.

    Args:
        email (str): account of the player
    Returns:
        Optional[dict]: `id`, `score`, `wins` and `coins`, or None when the
            account has no player profile
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT p.id, p.score, p.wins, p.coins
                FROM player p
                JOIN users u ON u.id = p.user_id
                WHERE u.email = %(email)s
                """,
                {"email": email},
            )
            row = cur.fetchone()

            return dict(row) if row else None
    finally:
        connection.close()


def snapshot_player_totals() -> list[dict]:
    """Every player's totals, to be handed back to restore_player_totals.

    Closing a tournament pays for real, and the seeded players are shared with
    every other suite and with whoever is using the development database.

    Returns:
        list[dict]: one `id`, `score`, `wins` and `coins` per player
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT id, score, wins, coins FROM player ORDER BY id")

            return [dict(row) for row in cur.fetchall()]
    finally:
        connection.close()


def restore_player_totals(totals: list[dict]) -> None:
    """Put every player's totals back to what the test found.

    Args:
        totals (list[dict]): snapshot taken by snapshot_player_totals
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            for row in totals:
                cur.execute(
                    """
                    UPDATE player
                    SET score = %(score)s,
                        wins = %(wins)s,
                        coins = %(coins)s
                    WHERE id = %(id)s
                    """,
                    row,
                )
            connection.commit()
    finally:
        connection.close()


def snapshot_cosmetics() -> dict:
    """The items won by playing or by award, and the bells about them, that exist now.

    Closing a tournament counts its players and hands out achievements, which are
    possessions and notifications of the shared seeded players.

    Returns:
        dict: ids of the `player_item` rows (`items`) and of the cosmetic notifications
            (`notifications`)
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT id FROM player_item WHERE source IN ('achievement', 'award')")
            items = [row["id"] for row in cur.fetchall()]
            cur.execute(
                "SELECT id FROM notification "
                "WHERE type IN ('cosmetic_unlocked', 'cosmetic_awarded')"
            )

            return {"items": items, "notifications": [row["id"] for row in cur.fetchall()]}
    finally:
        connection.close()


def restore_cosmetics(known: dict) -> None:
    """Delete the achievements, awards and bells created since the snapshot.

    Args:
        known (dict): what snapshot_cosmetics found
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                DELETE FROM player_item
                WHERE source IN ('achievement', 'award') AND id <> ALL(%(known)s)
                """,
                {"known": known["items"]},
            )
            cur.execute(
                """
                DELETE FROM notification
                WHERE type IN ('cosmetic_unlocked', 'cosmetic_awarded') AND id <> ALL(%(known)s)
                """,
                {"known": known["notifications"]},
            )
            connection.commit()
    finally:
        connection.close()


def seed_active_registrations(tournament_id: int, players: int) -> list[int]:
    """Put extra confirmed players in a tournament, straight through SQL.

    The categories that pay anything demand a minimum turnout, so a test of
    what a placement is worth needs a field and not one player. Signing up
    through the API would mean one account and one password per filler player;
    the seeded players are already there, and purge_tournament wipes the rows
    again afterwards.

    Players already registered in the tournament are left alone, so the one
    the test drives keeps the registration it signed up with.

    Args:
        tournament_id (int): tournament to fill
        players (int): how many extra players to seat
    Returns:
        list[int]: registration ids created, oldest first
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO registration (player_id, tournament_id, status, registered_at)
                SELECT p.id, %(tournament_id)s, 'confirmed', LOCALTIMESTAMP
                FROM player p
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM registration r
                    WHERE r.tournament_id = %(tournament_id)s
                      AND r.player_id = p.id
                )
                ORDER BY p.id
                LIMIT %(players)s
                RETURNING id
                """,
                {"tournament_id": tournament_id, "players": players},
            )
            created = [row["id"] for row in cur.fetchall()]
            connection.commit()

            return created
    finally:
        connection.close()


def active_registration_ids(tournament_id: int) -> list[int]:
    """Registrations of a tournament that hold a seat, oldest first.

    The field of the afternoon, which is what the batch check-in is handed:
    whoever gave the seat back or never left the queue is not part of it, and
    the check-in would refuse them.

    Args:
        tournament_id (int): tournament whose field to read
    Returns:
        list[int]: registration ids in the order they signed up
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id
                FROM registration
                WHERE tournament_id = %(id)s
                  AND status IN ('confirmed', 'checked_in')
                ORDER BY registered_at, id
                """,
                {"id": tournament_id},
            )

            return [row["id"] for row in cur.fetchall()]
    finally:
        connection.close()


def put_under_way(
    client: TestClient, organizer: dict, tournament_id: int
) -> Response:
    """Take a published tournament through the check-in and the start.

    Typing the standings belongs to a tournament somebody started, and
    `in_progress` is written by the start route alone — no date derives it.
    Every suite whose subject is what closing a tournament pays, rather than
    the boundary itself, needs the afternoon to have begun first, and this is
    that step: tick the whole field and press start, the two calls the
    organizer makes on the day. Moving the dates stayed with the caller,
    because the start also demands that the sign-ups be shut and the start
    time have come.

    Args:
        client (TestClient): client of the suite
        organizer (dict): authorization header of the owning organizer
        tournament_id (int): tournament to put under way
    Returns:
        Response: answer of the start route
    Raises:
        AssertionError: the batch check-in was refused, which would leave the
            start refused too for a reason that has nothing to do with the test
    """
    checked_in = client.post(
        f"/organizers/me/tournaments/{tournament_id}/registrations/check-in",
        json={"registrationIds": active_registration_ids(tournament_id)},
        headers=organizer,
    )

    if checked_in.status_code != 200:
        raise AssertionError(f"check-in refused: {checked_in.text}")

    return client.post(
        f"/organizers/me/tournaments/{tournament_id}/start",
        headers=organizer,
    )


# A second organizer, seeded and deleted again by whoever needs it. The
# development database comes with exactly one, and "somebody else's
# tournament" cannot be told apart from "my tournament" without a second
# account to ask with. It lives here because more than one suite needs it:
# cancelling and starting are both refused to a stranger, and two copies of
# this SQL would be two accounts to clean up after.
STRANGER_EMAIL = "e2e-stranger-organizer@example.com"
STRANGER_NAME = "E2E - organizador de outra loja"


def create_stranger_organizer() -> int:
    """Seed a second organizer account straight through SQL.

    Signing up sends an e-mail, and the subject of these suites is never
    onboarding. The account owns no company, which is all they need of it: it
    only ever asks for somebody else's tournament.

    Returns:
        int: id of the organizer profile that was created
    """
    delete_stranger_organizer()

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (name, email, phone, status, password)
                VALUES (%(name)s, %(email)s, %(phone)s, TRUE, %(password)s)
                RETURNING id
                """,
                {
                    "name": STRANGER_NAME,
                    "email": STRANGER_EMAIL,
                    # The column is nullable and `User.phone` is not, so a row
                    # with no phone cannot be loaded at all. Written out
                    # here rather than left null, because the subject of
                    # these suites is not that mismatch.
                    "phone": "11999990000",
                    # Never signed in with: the suite mints its own token.
                    "password": "not-a-usable-hash",
                },
            )
            user_id = cur.fetchone()["id"]

            cur.execute(
                """
                INSERT INTO organizer (user_id, name, email)
                VALUES (%(user_id)s, %(name)s, %(email)s)
                RETURNING id
                """,
                {"user_id": user_id, "name": STRANGER_NAME, "email": STRANGER_EMAIL},
            )
            organizer_id = cur.fetchone()["id"]
            connection.commit()

            return organizer_id
    finally:
        connection.close()


def delete_stranger_organizer() -> None:
    """Remove the seeded second organizer and the account behind it."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                DELETE FROM organizer
                WHERE user_id IN (SELECT id FROM users WHERE email = %(email)s)
                """,
                {"email": STRANGER_EMAIL},
            )
            cur.execute(
                "DELETE FROM users WHERE email = %(email)s", {"email": STRANGER_EMAIL}
            )
            connection.commit()
    finally:
        connection.close()


def purge_audit(*, entry_ids: Optional[list[int]] = None) -> None:
    """Delete the audit entries a test caused, and only those.

    The product never deletes an entry — an undo writes a new one — which is
    exactly why a test has to clean up after itself here. By id and never by
    record: the development database is shared, and the history a store
    already had is not this suite's to wipe. A no-op when the table is not
    there yet.

    Args:
        entry_ids (Optional[list[int]]): entries this test wrote
    """
    if not entry_ids or not table_exists("audit_entry"):
        return

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM audit_entry WHERE id = ANY(%(ids)s)",
                {"ids": list(entry_ids)},
            )
            connection.commit()
    finally:
        connection.close()


def audit_entries(*, entity: str = "company", entity_id: int) -> list[dict]:
    """The history of one record, newest first, straight from SQL.

    Read through SQL and not through the API, so an assertion about what the
    endpoint answers is not checked against the endpoint itself.

    Args:
        entity (str): kind of record
        entity_id (int): record whose history to read
    Returns:
        list[dict]: rows of audit_entry, newest first
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT id, entity, entity_id, user_id, action, field,
                       old_value, new_value, created_at
                FROM audit_entry
                WHERE entity = %(entity)s AND entity_id = %(entity_id)s
                ORDER BY id DESC
                """,
                {"entity": entity, "entity_id": entity_id},
            )

            return [dict(row) for row in cur.fetchall()]
    finally:
        connection.close()


def company_row(company_id: int) -> Optional[dict]:
    """The stored fields of a store, as the audit log compares them.

    Args:
        company_id (int): store to read
    Returns:
        Optional[dict]: `name`, `email`, `phone`, `is_headquarters` and
            `active`, or None when there is no such store
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT name, email, phone, is_headquarters, active
                FROM company
                WHERE id = %(id)s
                """,
                {"id": company_id},
            )
            row = cur.fetchone()

            return dict(row) if row else None
    finally:
        connection.close()


def restore_company(company_id: int, stored: dict) -> None:
    """Put a store back exactly as a test found it.

    The suites that drive the stores screen edit and deactivate a seeded
    store, because that is the only store the seeded organizer has. Whatever
    the test did to it — including an undo that was refused halfway — this
    hands it back.

    Args:
        company_id (int): store the test drove
        stored (dict): snapshot taken by company_row
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                UPDATE company
                SET name = %(name)s,
                    email = %(email)s,
                    phone = %(phone)s,
                    is_headquarters = %(is_headquarters)s,
                    active = %(active)s
                WHERE id = %(id)s
                """,
                {**stored, "id": company_id},
            )
            connection.commit()
    finally:
        connection.close()


def stamp(moment: datetime) -> str:
    """Format a moment the way the date columns of this schema store it.

    Args:
        moment (datetime): naive local time
    Returns:
        str: the moment as the API and the columns spell it
    """
    return moment.strftime(STAMP)


def reschedule(
    tournament_id: int,
    *,
    starts_in: timedelta,
    ends_in: timedelta,
    closes_in: timedelta,
) -> None:
    """Move the dates of a tournament, relative to the application clock.

    The API refuses to create a tournament that already started and refuses to
    publish one whose deadline has passed, both rightly. Creating a valid
    tournament and moving it afterwards is the only way to reach the states the
    clock derives without weakening either rule.

    Args:
        tournament_id (int): tournament to move
        starts_in (timedelta): how far from now it starts, negative for the past
        ends_in (timedelta): how far from now it ends
        closes_in (timedelta): how far from now the registrations close
    """
    now = datetime_utils.now()

    shift_tournament_dates(
        tournament_id,
        stamp(now + starts_in),
        stamp(now + ends_in),
        stamp(now + closes_in),
    )


def open_tournament(
    client: TestClient, headers: dict, company_id: int, **overrides
) -> int:
    """Create a tournament of a store and publish it, through the real routes.

    The pair is what every suite needs before it has anything to drive: a
    tournament is born as a draft, and a draft is invisible to the player side.

    Args:
        client (TestClient): client of the suite
        headers (dict): bearer header of the organizer who owns the store
        company_id (int): store the tournament belongs to
        **overrides: fields to replace in the body
    Returns:
        int: id of the published tournament
    Raises:
        AssertionError: when either route refuses
    """
    created = client.post(
        "/organizers/me/tournaments",
        json=tournament_payload(company_id, **overrides),
        headers=headers,
    )
    assert created.status_code == 201, created.text
    tournament_id = created.json()["id"]

    published = client.post(
        f"/organizers/me/tournaments/{tournament_id}/publish",
        headers=headers,
    )
    assert published.status_code == 200, published.text

    return tournament_id


# The Mercado Pago account the e2e suites connect to the seeded store when it
# has none: a paid tournament needs one to be created at all. The mp_user_id is
# the mark that the row is ours, so the cleanup never deletes a real account.
E2E_MP_USER_ID = 900000001
# Fernet key used only when MERCADO_PAGO_TOKEN_KEY is not set: it encrypts a
# fake token and nothing else, so it is not a secret.
E2E_TOKEN_KEY = base64.urlsafe_b64encode(b"e2e-only-key-not-a-secret-000000").decode()
E2E_WEBHOOK_SECRET = "e2e-webhook-secret"


NO_TOKEN_KEY = (
    "MERCADO_PAGO_TOKEN_KEY is not set: the store accounts of this suite cannot be read. "
    "Put a Fernet key in the .env (see .env.example)."
)


def require_token_key() -> None:
    """Skip, with the reason, a suite that reads the account of the store through the API.

    The fixed e2e key only encrypts the fake account; the app decrypts it with the key of
    the environment, so without that one the suite would fail in a cascade instead.

    Raises:
        unittest.SkipTest: MERCADO_PAGO_TOKEN_KEY is not set
    """
    if not ApiConfig.mercado_pago_token_key():
        raise unittest.SkipTest(NO_TOKEN_KEY)


def e2e_token_key() -> str:
    """The key the e2e suites encrypt the store tokens with.

    Returns:
        str: the configured key, or the fixed e2e key when none is set
    """
    return ApiConfig.mercado_pago_token_key() or E2E_TOKEN_KEY


def connect_test_payment_account(company_id: int) -> bool:
    """Give the store a fake Mercado Pago account, unless it already has one.

    Args:
        company_id (int): store of the seeded organizer
    Returns:
        bool: True when the row was created here and has to be removed after
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM company_payment_account WHERE company_id = %(id)s",
                {"id": company_id},
            )
            if cur.fetchone():
                return False
    finally:
        connection.close()

    moment = datetime_utils.now()

    with patch.object(ApiConfig, "mercado_pago_token_key", return_value=e2e_token_key()):
        CompanyPaymentAccountsRepository().save(
            PaymentAccount(
                company_id=company_id,
                mp_user_id=E2E_MP_USER_ID,
                access_token="E2E-access-token",
                refresh_token="E2E-refresh-token",
                expires_at=moment + timedelta(days=180),
                created_at=moment,
                updated_at=moment,
            )
        )

    return True


def disconnect_test_payment_account(company_id: int) -> None:
    """Remove the fake account connect_test_payment_account created.

    Args:
        company_id (int): store of the seeded organizer
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                DELETE FROM company_payment_account
                WHERE company_id = %(id)s AND mp_user_id = %(mp_user_id)s
                """,
                {"id": company_id, "mp_user_id": E2E_MP_USER_ID},
            )
            connection.commit()
    finally:
        connection.close()


def seeded_organizer_plan() -> dict:
    """Name and free tournament limit of the plan of the seeded organizer.

    Returns:
        dict: `name` and `free_tournament_limit`, None when unlimited
    Raises:
        unittest.SkipTest: the column of changeSet 037 is not there yet
    """
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                """
                SELECT p.name, p.free_tournament_limit
                FROM subscription s
                JOIN plan p ON p.id = s.plan_id
                JOIN organizer o ON o.id = s.organizer_id
                JOIN users u ON u.id = o.user_id
                WHERE u.email = %(email)s
                """,
                {"email": ORGANIZER_EMAIL},
            )

            return cur.fetchone()
    except errors.UndefinedColumn as exc:
        raise unittest.SkipTest("changeSet 037 was not applied") from exc
    finally:
        connection.close()


def free_tournament_slots_left(company_id: int) -> Optional[int]:
    """Free tournaments the store can still create this month.

    The seeded store is shared with whoever uses the development database, and
    its real free tournaments of the month count too: no suite may assume a
    slot is left.

    Args:
        company_id (int): store of the seeded organizer
    Returns:
        Optional[int]: slots left, None on a plan with no limit
    Raises:
        unittest.SkipTest: the column of changeSet 037 is not there yet
    """
    limit = seeded_organizer_plan()["free_tournament_limit"]

    if limit is None:
        return None

    used = TournamentsRepository().count_free_by_company_in_month(
        company_id=company_id, moment=datetime_utils.now()
    )

    return limit - used


def gateway_stamp(moment: datetime) -> str:
    """A moment of the platform as the gateway spells a date: with the offset of Brasília."""
    return moment.replace(tzinfo=datetime_utils.APP_TIMEZONE).isoformat(timespec="milliseconds")


class FakeMercadoPago:
    """Stands in for the gateway, so no e2e suite ever calls Mercado Pago.

    It remembers the reference of every checkout, approves every payment of
    one of them, and accepts every refund, keeping each for the assertions.
    """

    def __init__(self):
        self.preferences: list[dict] = []
        self.refunds: list[dict] = []
        self._payments: dict[str, dict] = {}
        self._created: dict[str, datetime] = {}
        # Fields of a payment that replace what the gateway answers for it, by payment id:
        # a Pix still `pending`, a payment later `refunded`, its `date_of_expiration`.
        self.overrides: dict[str, dict] = {}
        # A failure to answer the refund with, when a test wants the gateway to refuse it.
        self.refund_error: Optional[Exception] = None
        # When set, a payment already refunded cannot be refunded again: the gateway refuses it,
        # as the real one does for a second notification that gets past the first.
        self.reject_repeated_refunds = False
        # When set, a refund with a key already used answers what it answered before and
        # refunds nothing more, as the idempotency key of the real gateway does.
        self.idempotent_refunds = False
        self._refund_lock = threading.Lock()
        # What the search by our reference answers, per reference; and a failure to answer.
        self.searchable: dict[str, list[dict]] = {}
        self.search_error: Optional[Exception] = None
        # How many times the search by our reference was asked.
        self.searches = 0

    def create_registration_preference(self, **preference) -> dict:
        """Remember the preference and answer a checkout url."""
        self.preferences.append(preference)
        return {"init_point": f"https://e2e.invalid/checkout/{len(self.preferences)}"}

    def get_payment(self, payment_id: str, **_) -> dict:
        """Answer an approved payment of the checkout it was made for."""
        preference = self._payments[payment_id]

        created = self._created.get(payment_id) or datetime_utils.now()

        return {
            "id": int(payment_id),
            "status": "approved",
            "external_reference": preference["external_reference"],
            "transaction_amount": preference["unit_price"],
            "date_created": gateway_stamp(created),
            **self.overrides.get(payment_id, {}),
        }

    def know_payment(self, payment_id: str, status: str) -> None:
        """Make the gateway know a payment that no checkout of ours made, in this status."""
        self._payments[payment_id] = {"external_reference": "unknown", "unit_price": 0}
        self.overrides[payment_id] = {"status": status}

    def search_payments(self, external_reference: str, **_) -> list[dict]:
        """Answer the payments put in place for a reference, or fail as the test asks."""
        self.searches += 1

        if self.search_error:
            raise self.search_error

        return list(self.searchable.get(external_reference, []))

    def put_payment(
        self, reference: str, status: str, created: datetime, payment_id: Optional[str] = None
    ) -> None:
        """Put a payment where the search of the gateway finds it."""
        self.searchable.setdefault(reference, []).append(
            {
                "id": int(payment_id) if payment_id else 700000000 + len(self.searchable),
                "status": status,
                "external_reference": reference,
                "date_created": gateway_stamp(created),
            }
        )

    def refund_payment(self, **refund) -> dict:
        """Accept the refund and remember it, or fail as the test asks."""
        if self.refund_error:
            raise self.refund_error

        with self._refund_lock:
            if self.reject_repeated_refunds and any(
                done["payment_id"] == refund["payment_id"] for done in self.refunds
            ):
                raise requests.HTTPError("The payment was already refunded.")

            if self.idempotent_refunds and any(
                done["idempotency_key"] == refund["idempotency_key"] for done in self.refunds
            ):
                return {"id": len(self.refunds), "status": "approved"}

            self.refunds.append(refund)

        return {"id": len(self.refunds), "status": "approved"}

    def pay_last_checkout(self, created: Optional[datetime] = None) -> str:
        """Pay the last checkout in full and answer the payment id.

        Args:
            created (Optional[datetime]): when the gateway says the payment was
                created, now when omitted
        """
        payment_id = str(800000000 + len(self._payments))
        self._payments[payment_id] = self.preferences[-1]

        if created:
            self._created[payment_id] = created

        return payment_id


def notify_payment(client: TestClient, *, company_id: int, payment_id: str) -> Response:
    """Post the signed notification Mercado Pago sends for a store payment.

    Args:
        client (TestClient): client of the suite
        company_id (int): store that received the payment
        payment_id (str): payment id
    Returns:
        Response: what the webhook answered
    """
    request_id = f"e2e-{payment_id}"
    ts = "1704908010"
    manifest = f"id:{payment_id};request-id:{request_id};ts:{ts};"
    digest = hmac.new(
        E2E_WEBHOOK_SECRET.encode(), manifest.encode(), hashlib.sha256
    ).hexdigest()

    return client.post(
        f"/webhooks/mercadopago?data.id={payment_id}&type=payment&company_id={company_id}",
        headers={"x-signature": f"ts={ts},v1={digest}", "x-request-id": request_id},
    )


def pay_via_webhook(
    client: TestClient,
    headers: dict,
    tournament_id: int,
    *,
    company_id: int,
    gateway: FakeMercadoPago,
) -> Response:
    """Pay for the seat the way the player does: checkout, then the webhook.

    Args:
        client (TestClient): client of the suite
        headers (dict): bearer header of the player paying
        tournament_id (int): tournament of the seat
        company_id (int): store hosting the tournament
        gateway (FakeMercadoPago): the fake gateway patched in by E2ETestCase
    Returns:
        Response: the refusal of the checkout when it refused, otherwise the
            registration as read back after the webhook
    Raises:
        AssertionError: when the webhook does not answer 200
    """
    checkout = client.post(
        f"/tournaments/{tournament_id}/registrations/me/checkout", headers=headers
    )

    if checkout.status_code != 200:
        return checkout

    notified = notify_payment(
        client, company_id=company_id, payment_id=gateway.pay_last_checkout()
    )
    assert notified.status_code == 200, notified.text

    return client.get(f"/tournaments/{tournament_id}/registrations/me", headers=headers)


def seat_player_via_api(
    client: TestClient,
    headers: dict,
    tournament_id: int,
    *,
    company_id: int,
    gateway: FakeMercadoPago,
) -> int:
    """Sign a player up for a tournament, through the route the screen uses.

    Through the API and not through SQL, because this is the seat the test then
    drives: a row written straight into the table would have skipped the very
    rules the registration is supposed to have gone through. A paid seat is
    paid too, through the checkout and the webhook of the fake gateway, so the
    seat comes back where a player who finished signing up would be.

    Args:
        client (TestClient): client of the suite
        headers (dict): bearer header of the player signing up
        tournament_id (int): tournament to sign up for
        company_id (int): store hosting the tournament
        gateway (FakeMercadoPago): the fake gateway patched in by E2ETestCase
    Returns:
        int: id of the registration
    Raises:
        AssertionError: when the route refuses
    """
    registered = client.post(
        f"/tournaments/{tournament_id}/registrations", headers=headers
    )
    assert registered.status_code in (200, 201), registered.text

    if registered.json()["status"] == "awaiting_payment":
        paid = pay_via_webhook(
            client, headers, tournament_id, company_id=company_id, gateway=gateway
        )
        assert paid.status_code == 200, paid.text

    return registered.json()["id"]


class E2ETestCase(TestCase):
    """A suite that drives the real API against the development database.

    Every one of them starts from the same things: a client, a token for the
    seeded organizer and one for the seeded player, and an active store of that
    organizer to hang a tournament off. A database without the store is a
    reason to skip, so that decision is made here once.

    A tournament left in `self.tournament_id` is deleted afterwards, and
    `snapshots_players` is for the suites that close one: closing pays for
    real, and the seeded players are shared with every other suite and with
    whoever is using the development database.

    Both are registered as cleanups instead of being written into a
    `tearDown`, so a subclass that needs a `tearDown` of its own does not have
    to remember to call `super()`, and so they still run when the `setUp` of a
    subclass raises halfway through.
    """

    snapshots_players = False

    def setUp(self):
        self.client = TestClient(app)
        self.organizer = auth_header(ORGANIZER_EMAIL)
        self.player = auth_header(PLAYER_EMAIL)
        self.tournament_id = None

        if self.snapshots_players:
            self.addCleanup(restore_player_totals, snapshot_player_totals())
            self.addCleanup(restore_cosmetics, snapshot_cosmetics())

        self.addCleanup(self._purge_tournament)

        self.company_id = active_company_id()
        if self.company_id is None:
            raise unittest.SkipTest(NO_ACTIVE_COMPANY)

        self._fake_the_gateway()

        if connect_test_payment_account(self.company_id):
            self.addCleanup(disconnect_test_payment_account, self.company_id)

    def _fake_the_gateway(self) -> None:
        """Put FakeMercadoPago in place of the gateway for the whole test.

        Also the webhook secret the fake notifications are signed with, and
        the token key when the environment has none.
        """
        self.gateway = FakeMercadoPago()
        patchers = [
            patch.object(
                MercadoPagoClient,
                name,
                side_effect=getattr(self.gateway, name),
            )
            for name in (
                "create_registration_preference",
                "get_payment",
                "refund_payment",
                "search_payments",
            )
        ]
        patchers.append(
            patch.object(
                ApiConfig, "mercado_pago_webhook_secret", return_value=E2E_WEBHOOK_SECRET
            )
        )
        patchers.append(
            patch.object(ApiConfig, "mercado_pago_token_key", return_value=e2e_token_key())
        )

        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def pay(self, tournament_id: Optional[int] = None, headers: Optional[dict] = None):
        """Pay for a seat through the checkout and the webhook of the fake gateway.

        Args:
            tournament_id (Optional[int]): tournament, `self.tournament_id`
                when omitted
            headers (Optional[dict]): bearer header, the seeded player when
                omitted
        Returns:
            Response: the refusal of the checkout, or the registration after
                the webhook
        """
        return pay_via_webhook(
            self.client,
            headers or self.player,
            self.tournament_id if tournament_id is None else tournament_id,
            company_id=self.company_id,
            gateway=self.gateway,
        )

    def _purge_tournament(self) -> None:
        """Delete the tournament of this test, if it created one at all."""
        if self.tournament_id:
            purge_tournament(self.tournament_id)

    def move_to_the_past(self) -> None:
        """Put the tournament two days behind, so it reads as already played.

        The API refuses to create a tournament that already started, which is
        right, and a tournament only pays once it has been played.
        """
        reschedule(
            self.tournament_id,
            starts_in=-timedelta(days=2),
            ends_in=-timedelta(days=2) + timedelta(hours=6),
            closes_in=-timedelta(days=3),
        )

    def move_to_the_day(self) -> None:
        """Put the start an hour behind and the end ahead: the event is now."""
        reschedule(
            self.tournament_id,
            starts_in=-timedelta(hours=1),
            ends_in=timedelta(hours=5),
            closes_in=-timedelta(hours=2),
        )

    def create_tournament(self, **overrides) -> int:
        """Create a tournament of the seeded store and leave it a draft.

        For the suites whose subject is read straight out of the tables, and
        which have no use for the tournament being visible to a player.

        Args:
            **overrides: fields to replace in the body
        Returns:
            int: id of the draft
        """
        created = self.client.post(
            "/organizers/me/tournaments",
            json=tournament_payload(self.company_id, **overrides),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)

        return created.json()["id"]

    def open_tournament(self, **overrides) -> int:
        """Create and publish a tournament of the seeded store.

        Args:
            **overrides: fields to replace in the body
        Returns:
            int: id of the published tournament
        """
        return open_tournament(
            self.client, self.organizer, self.company_id, **overrides
        )

    def require_free_tournament_slot(self) -> None:
        """Skip, with the reason, when the seeded store has no free tournament
        left this month: for the tests where a free tournament is the point.

        Raises:
            unittest.SkipTest: the month is used up, or changeSet 037 is missing
        """
        left = free_tournament_slots_left(self.company_id)

        if left is not None and left < 1:
            raise unittest.SkipTest(
                "the seeded store already used its free tournaments of the month"
            )

    def seat_player(
        self, tournament_id: Optional[int] = None, headers: Optional[dict] = None
    ) -> int:
        """Sign a player up, through the route the screen uses.

        Args:
            tournament_id (Optional[int]): tournament, `self.tournament_id`
                when omitted
            headers (Optional[dict]): bearer header, the seeded player when
                omitted
        Returns:
            int: id of the registration
        """
        return seat_player_via_api(
            self.client,
            headers or self.player,
            self.tournament_id if tournament_id is None else tournament_id,
            company_id=self.company_id,
            gateway=self.gateway,
        )
