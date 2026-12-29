"""Shared steps for API tests that run an event through the routes."""
import base64
import uuid
from datetime import UTC, datetime

import bcrypt
from cryptography.fernet import Fernet

from app.db.mongo import DB_NAME
from app.repositories.event_repository import EventRepository
from app.tests.conftest import ADMIN_TOKEN, _fake_mongo
from app.tests.fakes import FakeMongoClient

# The key Venue secrets (Checkfront credentials) are sealed with in tests
SECRETS_KEY = Fernet.generate_key().decode()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def generate(client, token, event_id):
    """Generate the event's Pool Play; returns its matches."""
    response = client.post(f"/event/{event_id}/swiss/generate", headers=headers(token))
    assert response.status_code == 200
    return response.json()


def throw_round(client, token, match, sequence, axes_1, axes_2):
    """Round ``sequence`` of ``match``: Player 1 throws ``axes_1`` and Player 2
    ``axes_2`` (lists of points), taking turns. Returns the round_id."""
    auth = headers(token)
    pair = {k: match[k] for k in ("match_id", "player_1_id", "player_2_id")}
    round_id = client.post("/round", json={**pair, "sequence": sequence}, headers=auth).json()["round_id"]
    turns = [(match["player_1_id"], axes_1), (match["player_2_id"], axes_2)]
    for i in range(max(len(axes_1), len(axes_2))):
        for player, axes in turns:
            if i < len(axes):
                throw = {"player_id": player, "round_id": round_id, "match_id": match["match_id"], "points": axes[i]}
                response = client.post("/throw/submit", json=throw, headers=auth)
                assert response.status_code == 200, response.text
    return round_id


def decide(client, token, match_id):
    """Throw every Round of a Match, Player 1 taking each 25 to 0, so it can be finished."""
    match = client.get(f"/match/{match_id}", headers=headers(token)).json()
    for sequence in range(1, match["rounds_per_match"] + 1):
        throw_round(client, token, match, sequence, [5] * 5, [0] * 5)


def play(client, token, match, player, rounds, tie_breaker=()):
    """Throw ``rounds`` (pairs of (player's points, other side's points)), one
    Round each, then the Tie Breaker's attempts (pairs the same way; a 7 or 6
    is a called Clutch), then finish. Each pair is a Round's first axes; the
    rest of its axes, and any Rounds the Match has beyond ``rounds``, are 0s,
    so the Match is decided as the pairs say."""
    auth = headers(token)
    p1_is_player = match["player_1_id"] == player
    for sequence in range(1, max(len(rounds), match["rounds_per_match"]) + 1):
        mine, theirs = rounds[sequence - 1] if sequence <= len(rounds) else (0, 0)
        first, second = (mine, theirs) if p1_is_player else (theirs, mine)
        throw_round(client, token, match, sequence, [first, 0, 0, 0, 0], [second, 0, 0, 0, 0])
    a, b = match["player_1_id"], match["player_2_id"]
    me, other = (a, b) if p1_is_player else (b, a)
    for attempt, (mine, theirs) in enumerate(tie_breaker, start=1):
        for who, points in ((me, mine), (other, theirs)):
            throw = {"player_id": who, "tie_breaker_attempt": attempt, "match_id": match["match_id"],
                     "points": points, "clutch_called": points > 5}
            response = client.post("/throw/submit", json=throw, headers=auth)
            assert response.status_code == 200, response.text
    finished = client.post(f"/match/{match['match_id']}/finish", headers=auth)
    assert finished.status_code == 200, finished.text


def open_match(client, token, match_id):
    """Take the Match's Lock, as the app does when Staff open a Match, which a
    finished Match needs before its scores can be edited."""
    response = client.post(f"/match/{match_id}/lock", headers=headers(token))
    assert response.status_code == 200, response.text


def win(client, token, match, winner):
    """One Round in which ``winner`` outscores the opponent, then finish."""
    play(client, token, match, winner, [(5, 1)])


# --- Venue accounts ------------------------------------------------------------

def new_account(prefix: str, password: str = "venuepassword", is_admin: bool = False) -> dict:
    """A fresh venue User with its own name, so tests never share a floor."""
    name = f"{prefix}-{uuid.uuid4().hex[:8]}"
    doc = {
        "user_id": str(uuid.uuid4()),
        "user_name": name,
        "email": f"{name}@example.com",
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode(),
        "created_at": datetime.now(UTC),
        "is_admin": is_admin,
    }
    _fake_mongo._get_or_create(DB_NAME, "users")._docs.append(doc)
    return {"user_id": doc["user_id"], "name": name, "password": password}


VENUE_ID = "venue-user-id"


def venue_repo():
    """Events in a store of their own, whose only User is ``VENUE_ID``."""
    mongo = FakeMongoClient()
    mongo._get_or_create(DB_NAME, "users")._docs.append({"user_id": VENUE_ID, "user_name": "venue"})
    return EventRepository(mongo)


def login(client, account, password=None):
    raw = f"{account['name']}:{password or account['password']}".encode()  # glossary-ok: code name
    return client.post("/auth/login", json={"credentials": base64.b64encode(raw).decode()})


def account_headers(client, account):
    """Auth headers for that venue User, signed in through the route."""
    response = login(client, account)
    assert response.status_code == 200, response.text
    return headers(response.json()["access_token"])


def post_admin_sign_in(client, account, password=None, **request):
    """The admin panel's reply to a sign-in, right or wrong."""
    raw = f"{account['name']}:{password or account['password']}".encode()  # glossary-ok: code name
    return client.post("/admin/login", data={"credentials": base64.b64encode(raw).decode()},
                       follow_redirects=False, **request)


def admin_sign_in(client, account):
    """The session cookie of an Admin signed in to the admin panel."""
    response = post_admin_sign_in(client, account)
    assert response.status_code == 302, response.text
    return {"admin_session": response.cookies["admin_session"]}


def admin_cookies():
    """The session cookie of an Admin who is always signed in (see conftest.py)."""
    return {"admin_session": ADMIN_TOKEN}


def tv_snapshot(match_id="match", **changes):
    """What the app publishes to a Lane (app/src/tvSnapshot.ts), with Round 1 under way."""
    empty = [None] * 4
    return {
        "match_id": match_id, "event_id": None, "player1Name": "Ann", "player2Name": "Ben",
        "leftName": "Ann", "rightName": "Ben",
        "leftScores": [{"value": 3, "drop": False}, *empty], "rightScores": [None, *empty],
        "totalRounds": 2, "displayRound": 1,
        "roundRows": [{"round": 1, "t1": 3, "t2": 0, "status": "in-progress"},
                      {"round": 2, "t1": None, "t2": None, "status": "pending"}],
        "eventName": "Night", "gameWinner": None, "showTiebreak": False, "updatedAt": 1767225600000,
        **changes,
    }


# --- Clients and the Lock ----------------------------------------------------

def as_client(token, client_id):
    """Auth headers for one Client (iPad): the Lock is held per Client."""
    return {**headers(token), "X-Client-ID": client_id}


def new_match(client, token):
    """A two-Round Match between player_1 and player_2 in a new Event; returns its id."""
    auth = as_client(token, "ipad-one")
    event_id = client.post("/event", json={"event_name": "Lock Event", "players": ["Alice", "Bob"]},
                           headers=auth).json()["event_id"]
    body = {"event_id": event_id, "player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1,
            "rounds_per_match": 2}
    return client.post("/match", json=body, headers=auth).json()["match_id"]


def new_round(client, token, match_id):
    """Round 1 of the Match; returns its id."""
    body = {"match_id": match_id, "player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}
    return client.post("/round", json=body, headers=as_client(token, "ipad-one")).json()["round_id"]


def new_throw(client, token, match_id, round_id):
    """A 3 by player_1 in the Round; returns its id."""
    payload = {"player_id": "player_1", "round_id": round_id, "match_id": match_id, "points": 3}
    return client.post("/throw/submit", json=payload, headers=as_client(token, "ipad-one")).json()["throw_id"]


def lock(client, token, match_id, client_id="ipad-one"):
    """``client_id`` takes the Match's Lock."""
    response = client.post(f"/match/{match_id}/lock", headers=as_client(token, client_id))
    assert response.status_code == 200


def finished_match(client, token):
    """A decided Match, finished by ipad-one, which still holds its Lock; returns its id."""
    match_id = new_match(client, token)
    decide(client, token, match_id)
    lock(client, token, match_id)
    assert client.post(f"/match/{match_id}/finish", headers=as_client(token, "ipad-one")).status_code == 200
    return match_id
