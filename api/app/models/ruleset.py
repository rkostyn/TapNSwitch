from typing import Literal

# The scores a Throw can earn (see GLOSSARY.md). A Match or Event stored
# without one reads as IATF.
Ruleset = Literal["iatf", "urban"]

DEFAULT_RULESET: Ruleset = "iatf"

_NAMES: dict[Ruleset, str] = {"iatf": "IATF", "urban": "Urban"}
# Mirrors RULESETS in app/src/scoring/rules.ts
_SCORES: dict[Ruleset, tuple[int, ...]] = {"iatf": (0, 1, 3, 5), "urban": (0, 1, 2, 3, 4, 5)}
_CLUTCH_SCORES: dict[Ruleset, tuple[int, ...]] = {"iatf": (0, 7), "urban": (0, 6, 7)}


_HAS_DROP: dict[Ruleset, bool] = {"iatf": True, "urban": False}


def throw_error(ruleset: Ruleset, points: int, clutch_called: bool, is_drop: bool) -> str | None:
    """Why a Throw's points aren't valid under `ruleset`, or None if they are."""
    name = _NAMES[ruleset]
    if is_drop and not _HAS_DROP[ruleset]:
        return f"{name} has no Drop; score a dropped axe as 0"
    if is_drop and points != 0:
        return f"A Drop scores 0, not {points}"
    scores, clutch_scores = _SCORES[ruleset], _CLUTCH_SCORES[ruleset]
    allowed = clutch_scores if clutch_called else scores
    if points in allowed:
        return None
    if clutch_called:
        return f"A called Clutch under {name} scores {_listed(clutch_scores)}, not {points}"
    if points in clutch_scores:
        return f"{points} under {name} needs a called Clutch"
    return f"{points} is not a score under {name}; allowed: {_listed(scores)}"


def _listed(scores: tuple[int, ...]) -> str:
    return ", ".join(map(str, scores))


def ruleset_or_default(value: object) -> Ruleset:
    """A stored Ruleset, or IATF when it's missing or unknown."""
    return value if value in _NAMES else DEFAULT_RULESET  # type: ignore[return-value]
