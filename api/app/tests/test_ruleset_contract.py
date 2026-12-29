"""The API's Ruleset scores match docs/rulesets.json, which the app is tested against too."""
import json
from pathlib import Path

from app.models.ruleset import RULESETS

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "rulesets.json"


def test_every_ruleset_matches_the_shared_scores():
    expected = json.loads(CONTRACT.read_text())["rulesets"]
    actual = {
        key: {
            "name": r.name,
            "scores": sorted(r.scores),
            "clutchScores": sorted(r.clutch_scores),
            "drop": r.drop,
            "bull": r.bull,
        }
        for key, r in RULESETS.items()
    }
    assert actual == expected
