"""Generating the scores or the Bracket while Pool Play Matches are unfinished
is refused unless Staff say to go ahead."""
import pytest

from app.tests.helpers import generate, headers, open_match, win


def _event(client, token, pairing_style, players=("Ann", "Ben", "Cat", "Dov")):
    body = {"event_name": "Early", "event_type": "tournament", "players": list(players)}
    event_id = client.post("/event", json=body, headers=headers(token)).json()["event_id"]
    config = {"swiss_matches_per_player": 2, "swiss_rounds_per_match": 1, "pairing_style": pairing_style}
    assert client.put(f"/event/{event_id}/swiss-config", json=config, headers=headers(token)).status_code == 200
    return event_id


def _post(client, token, event_id, stage, **params):
    path = {"scores": "swiss/scores", "bracket": "bracket/generate"}[stage]
    body = {} if stage == "bracket" else None
    return client.post(f"/event/{event_id}/{path}", params=params, json=body, headers=headers(token))


@pytest.mark.parametrize("pairing_style, left", [("round_robin", 5), ("swiss", 1)])
def test_generating_the_scores_with_matches_left_needs_the_go_ahead(client, auth_token, pairing_style, left):
    event_id = _event(client, auth_token, pairing_style)
    first = generate(client, auth_token, event_id)[0]
    win(client, auth_token, first, first["player_1_id"])

    refused = _post(client, auth_token, event_id, "scores")

    assert refused.status_code == 409
    assert refused.json()["detail"]["unfinished"] == left
    assert f"{left} Pool Play Match" in refused.json()["detail"]["message"]
    assert client.get(f"/event/{event_id}", headers=headers(auth_token)).json()["standings_generated_at"] is None

    assert _post(client, auth_token, event_id, "scores", force=True).status_code == 200


def test_a_match_left_open_in_an_earlier_swiss_round_counts(client, auth_token):
    event_id = _event(client, auth_token, "swiss")
    first, _left_open = generate(client, auth_token, event_id)
    win(client, auth_token, first, first["player_1_id"])
    matches = client.post(f"/event/{event_id}/swiss/next-round", params={"force": True}, headers=headers(auth_token)).json()
    for match in (m for m in matches if m["swiss_round"] == 2):
        win(client, auth_token, match, match["player_1_id"])

    assert _post(client, auth_token, event_id, "scores").json()["detail"]["unfinished"] == 1


@pytest.mark.parametrize("pairing_style", ["round_robin", "swiss"])
def test_generating_the_bracket_with_matches_left_needs_the_go_ahead(client, auth_token, pairing_style):
    event_id = _event(client, auth_token, pairing_style)
    first, *others = generate(client, auth_token, event_id)
    win(client, auth_token, first, first["player_1_id"])
    assert _post(client, auth_token, event_id, "scores", force=True).status_code == 200

    refused = _post(client, auth_token, event_id, "bracket")

    assert refused.status_code == 409
    assert refused.json()["detail"]["unfinished"] == len(others)
    assert client.get(f"/event/{event_id}/bracket", headers=headers(auth_token)).json() == []
    assert _post(client, auth_token, event_id, "bracket", force=True).status_code == 200


def test_a_match_reopened_after_generate_scores_counts_when_the_bracket_is_generated(client, auth_token):
    event_id = _event(client, auth_token, "swiss")
    matches = generate(client, auth_token, event_id)
    for match in matches:
        win(client, auth_token, match, match["player_1_id"])
    assert _post(client, auth_token, event_id, "scores").status_code == 200
    open_match(client, auth_token, matches[0]["match_id"])
    assert client.post(f"/match/{matches[0]['match_id']}/reopen", headers=headers(auth_token)).status_code == 200

    assert _post(client, auth_token, event_id, "bracket").json()["detail"]["unfinished"] == 1


@pytest.mark.parametrize("pairing_style", ["round_robin", "swiss"])
def test_nothing_is_asked_once_every_pool_play_match_is_finished(client, auth_token, pairing_style):
    event_id = _event(client, auth_token, pairing_style, players=("Ann", "Ben"))
    for match in generate(client, auth_token, event_id):
        win(client, auth_token, match, match["player_1_id"])

    assert _post(client, auth_token, event_id, "scores").status_code == 200
    assert _post(client, auth_token, event_id, "bracket").status_code == 200
