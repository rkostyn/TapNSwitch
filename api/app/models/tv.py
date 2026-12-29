"""What a scoring Client publishes to its Lane for the Lane TV to show
(``PUT /tv/lane/{lane_id}``). Mirrors app/src/tvSnapshot.ts; anything else is
refused, because it goes out on a public screen."""
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _Published(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TvThrow(_Published):
    value: int = Field(ge=0)
    drop: bool = False


class TvRoundRow(_Published):
    round: int = Field(ge=1)
    # Player 1's and Player 2's totals, null until the Round starts
    t1: Optional[int]
    t2: Optional[int]
    status: Literal["p1", "p2", "tie", "in-progress", "pending"]


class TvSnapshot(_Published):
    match_id: str = Field(min_length=1, max_length=64)
    event_id: Optional[str] = Field(max_length=64)
    player1Name: str
    player2Name: str
    leftName: str
    rightName: str
    leftScores: list[Optional[TvThrow]]
    rightScores: list[Optional[TvThrow]]
    totalRounds: int = Field(ge=1)
    displayRound: int = Field(ge=1)
    roundRows: list[TvRoundRow]
    eventName: str
    gameWinner: Optional[str]
    showTiebreak: bool
    updatedAt: int
