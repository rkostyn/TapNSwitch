from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.models.ruleset import DEFAULT_RULESET, Ruleset
from app.models.tie_breaker import TieBreakerAttempt

# Rounds in a Match of a new Event, or a new Match on its own. An Event or a Match
# stored without the field is older than this default and keeps the 2 it was made with.
DEFAULT_ROUNDS_PER_MATCH = 3
STORED_ROUNDS_PER_MATCH = 2


class MatchCreate(BaseModel):
    event_id: Optional[str] = Field(default=None, max_length=64)
    player_1_id: str = Field(min_length=1, max_length=64)
    player_2_id: str = Field(min_length=1, max_length=64)
    sequence: int = Field(ge=1)
    match_type: str = Field(default="swiss", pattern="^(swiss|bracket)$")
    rounds_per_match: int = Field(default=DEFAULT_ROUNDS_PER_MATCH, ge=1, le=10)
    # A Casual Match keeps the Ruleset it was created with
    ruleset: Ruleset = DEFAULT_RULESET


class MatchRoundsUpdate(BaseModel):
    rounds_per_match: int = Field(ge=1, le=10)


class Match(BaseModel):
    match_id: str
    event_id: Optional[str] = None
    player_1_id: Optional[str] = None
    player_2_id: Optional[str] = None
    sequence: int
    match_type: str = "swiss"
    rounds_per_match: int = STORED_ROUNDS_PER_MATCH
    bracket_round: Optional[int] = None
    bracket_slot: Optional[int] = None
    winner_id: Optional[str] = None
    timestamp: datetime
    is_locked: bool = False
    locked_by: Optional[str] = None
    locked_at: Optional[datetime] = None
    is_finished: bool = False
    finished_at: Optional[datetime] = None
    # Set as the Match's delete starts: its Rounds and Throws take no more changes
    is_being_removed: bool = False
    arena_id: Optional[str] = None
    # Swiss round (1, 2, ...) of a swiss-paired group match
    swiss_round: Optional[int] = None
    # Who a match outside any event belongs to (an event's matches belong to its owner)
    owner: Optional[str] = None
    # Matches stored before Rulesets existed have none: they score as IATF
    ruleset: Ruleset = DEFAULT_RULESET
    # The Tie Breaker's attempts in order; empty unless the Match went to one
    tie_breaker: list[TieBreakerAttempt] = []
