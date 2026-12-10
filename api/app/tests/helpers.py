"""Shared steps for API tests that run an event through the routes."""


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def generate(client, token, event_id):
    """Generate the event's Pool Play; returns its matches."""
    response = client.post(f"/event/{event_id}/swiss/generate", headers=headers(token))
    assert response.status_code == 200
    return response.json()


def play(client, token, match, player, rounds, tie_breaker=()):
    """Throw ``rounds`` (pairs of (player's points, other side's points)), one
    Round each, then the Tie Breaker's attempts (pairs the same way; a 7 or 6
    is a called Clutch), then finish."""
    auth = headers(token)
    a, b = match["player_1_id"], match["player_2_id"]
    me, other = (a, b) if a == player else (b, a)
    pair = {k: match[k] for k in ("match_id", "player_1_id", "player_2_id")}
    for sequence, (mine, theirs) in enumerate(rounds, start=1):
        round_id = client.post("/round", json={**pair, "sequence": sequence}, headers=auth).json()["round_id"]
        for who, points in ((me, mine), (other, theirs)):
            throw = {"player_id": who, "round_id": round_id, "match_id": match["match_id"],
                     "event_id": match["event_id"], "points": points}
            assert client.post("/throw/submit", json=throw, headers=auth).status_code == 200
    for attempt, (mine, theirs) in enumerate(tie_breaker, start=1):
        for who, points in ((me, mine), (other, theirs)):
            throw = {"player_id": who, "tie_breaker_attempt": attempt, "match_id": match["match_id"],
                     "points": points, "clutch_called": points > 5}
            response = client.post("/throw/submit", json=throw, headers=auth)
            assert response.status_code == 200, response.text
    assert client.post(f"/match/{match['match_id']}/finish", headers=auth).status_code == 200


def win(client, token, match, winner):
    """One Round in which ``winner`` outscores the opponent, then finish."""
    play(client, token, match, winner, [(5, 1)])
