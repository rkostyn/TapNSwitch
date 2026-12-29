"""PUT /tv/lane/{lane_id} takes what the app publishes and nothing else: the
body goes out on a public screen."""
import re
from pathlib import Path

import pytest

from app.models.tv import TvRoundRow, TvSnapshot, TvThrow
from app.tests.helpers import account_headers, new_account, tv_snapshot

pytestmark = pytest.mark.usefixtures("no_rate_limits")

APP_SNAPSHOT = Path(__file__).resolve().parents[3] / "app" / "src" / "tvSnapshot.ts"


@pytest.fixture
def publish(client):
    headers = account_headers(client, new_account("tv-body"))
    return lambda body: client.put("/tv/lane/red-1", json=body, headers=headers)


def _without(field):
    return {k: v for k, v in tv_snapshot().items() if k != field}


def test_a_snapshot_as_the_app_sends_it_is_published(publish):
    assert publish(tv_snapshot()).status_code == 200
    tie_breaker = [{"value": 7, "drop": False}, {"value": 0, "drop": True}, None, None, None, None]
    assert publish(tv_snapshot(showTiebreak=True, gameWinner="Ann", event_id="e", leftScores=tie_breaker)).status_code == 200


@pytest.mark.parametrize("body", [
    {},
    _without("match_id"),
    _without("roundRows"),
    tv_snapshot(match_id=None),
    tv_snapshot(extra="anything"),
    tv_snapshot(leftName=["Ann"]),
    tv_snapshot(totalRounds="2"),
    tv_snapshot(leftScores=[{"value": 3, "note": "anything"}]),
    tv_snapshot(leftScores=[3]),
    tv_snapshot(roundRows=[{"round": 1, "t1": 3, "t2": 0, "status": "anything"}]),
], ids=["empty", "no match", "no rounds", "null match", "extra field", "list for a name", "text for a number",
        "extra throw field", "bare points", "unknown status"])
def test_anything_else_is_refused(publish, body):
    assert publish(body).status_code == 422


def test_a_snapshot_over_the_size_limit_is_refused(publish):
    assert publish(tv_snapshot(eventName="x" * 33_000)).status_code == 413


@pytest.mark.parametrize("interface, model", [
    ("TvThrow", TvThrow), ("TvRoundRow", TvRoundRow), ("TvSnapshot", TvSnapshot),
])
def test_the_model_has_the_fields_the_app_sends(interface, model):
    body = re.search(rf"export interface {interface} \{{(.*?)^\}}", APP_SNAPSHOT.read_text(), re.S | re.M).group(1)
    assert set(re.findall(r"^  (\w+)\??:", body, re.M)) == set(model.model_fields)
