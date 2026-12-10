from typing import Literal, NamedTuple

# The scores a Throw can earn (see GLOSSARY.md). A Match or Event stored
# without one reads as IATF.
Ruleset = Literal["iatf", "urban"]

DEFAULT_RULESET: Ruleset = "iatf"


class RulesetDescription(NamedTuple):
    """One Ruleset; mirrors RulesetDescription in app/src/scoring/rules.ts."""

    # What Staff see, and what an error message names
    name: str
    # The scores a normal Throw can earn
    scores: tuple[int, ...]
    # The scores a called Clutch can earn
    clutch_scores: tuple[int, ...]
    # A dropped axe can be recorded as a Drop (scoring 0)
    drop: bool
    # A bullseye: both Players hitting one in the Tie Breaker unlocks clutch
    bull: int


# Mirrors RULESETS in app/src/scoring/rules.ts; both are tested against docs/rulesets.json
RULESETS: dict[Ruleset, RulesetDescription] = {
    "iatf": RulesetDescription(name="IATF", scores=(0, 1, 3, 5), clutch_scores=(0, 7), drop=True, bull=5),
    "urban": RulesetDescription(name="Urban", scores=(0, 1, 2, 3, 4, 5), clutch_scores=(0, 6, 7), drop=False, bull=5),
}


def throw_error(ruleset: Ruleset, points: int, clutch_called: bool, is_drop: bool) -> str | None:
    """Why a Throw's points aren't valid under `ruleset`, or None if they are."""
    rules = RULESETS[ruleset]
    if is_drop and not rules.drop:
        return f"{rules.name} has no Drop; score a dropped axe as 0"
    if is_drop and points != 0:
        return f"A Drop scores 0, not {points}"
    allowed = rules.clutch_scores if clutch_called else rules.scores
    if points in allowed:
        return None
    if clutch_called:
        return f"A called Clutch under {rules.name} scores {_listed(rules.clutch_scores)}, not {points}"
    if points in rules.clutch_scores:
        return f"{points} under {rules.name} needs a called Clutch"
    return f"{points} is not a score under {rules.name}; allowed: {_listed(rules.scores)}"


def _listed(scores: tuple[int, ...]) -> str:
    return ", ".join(map(str, scores))


def ruleset_or_default(value: object) -> Ruleset:
    """A stored Ruleset, or IATF when it's missing or unknown."""
    return value if value in RULESETS else DEFAULT_RULESET  # type: ignore[return-value]
