from datetime import datetime
from typing import Literal

from pydantic import BaseModel

# Bull: one Throw each at the bull. Clutch: unlocked once both hit the bull.
TieBreakerPhase = Literal["bull", "clutch"]


class TieBreakerThrow(BaseModel):
    """A Throw in a Tie Breaker attempt. It belongs to no Round."""

    throw_id: str
    timestamp: datetime
    player_id: str
    points: int
    clutch_called: bool = False
    is_drop: bool = False


class TieBreakerAttempt(BaseModel):
    """One Throw each in the Tie Breaker (see GLOSSARY.md: Tie Breaker attempt).
    Stored in order on its Match; it is not a Round."""

    phase: TieBreakerPhase
    throws: list[TieBreakerThrow] = []
