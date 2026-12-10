"""Shared steps for API tests that run an event through the routes."""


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


def win(client, token, match, winner):
    """One Round in which ``winner`` outscores the opponent, then finish."""
    play(client, token, match, winner, [(5, 1)])
