from datetime import datetime
from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, Field, computed_field, model_validator

from app.models.match import DEFAULT_ROUNDS_PER_MATCH, STORED_ROUNDS_PER_MATCH
from app.models.ruleset import DEFAULT_RULESET, Ruleset

EventType = Literal["standard", "tournament"]
PairingStyle = Literal["round_robin", "swiss"]


def default_pairing_style(event_type: Optional[str]) -> PairingStyle:
    """Tournament events default to swiss; standard (everyday) events to round robin."""
    return "swiss" if event_type == "tournament" else "round_robin"


class EventCreate(BaseModel):
    event_name: str = Field(min_length=1, max_length=128)
    players: list[str] = Field(min_length=1)
    start_timestamp: Optional[datetime] = None
    swiss_matches_per_player: int = Field(default=2, ge=1, le=20)
    swiss_rounds_per_match: int = Field(default=DEFAULT_ROUNDS_PER_MATCH, ge=1, le=10)
    event_type: EventType = "standard"
    # How many of the top of the standings go on to the bracket; None: everyone
    bracket_size: Optional[int] = Field(default=None, ge=2, le=128)
    # Arenas (colors) to put the group on straight away
    arena_ids: list[str] = Field(default=[], max_length=12)
    # A Match level on Rounds goes to a Tie Breaker. Off: the higher total
    # score wins it, and level totals too make it a tie (a Bracket Match,
    # which needs a winner, still goes to a Tie Breaker then).
    tiebreakers: bool = True
    # End a round early once the trailing thrower can't catch up
    out_of_reach: bool = False
    # Play every round; off, a match ends once someone has won most of them
    play_all_rounds: bool = True
    # Rounds per match for the quarterfinals, semifinals and final (None: as the rest of the bracket)
    finals_rounds_per_match: Optional[int] = Field(default=None, ge=1, le=10)
    # How every Match in the Event is scored. Fixed once the Event is created.
    ruleset: Ruleset = DEFAULT_RULESET


class EventTypeUpdate(BaseModel):
    event_type: EventType


class PlayerAdd(BaseModel):
    player_name: str = Field(min_length=1, max_length=128)
    # The name is a Removed Player's, and Staff said this is someone else
    as_new: bool = False


class PlayerRename(BaseModel):
    player_name: str = Field(min_length=1, max_length=128)


# active: playing. left: left early, scores stay in the standings.
# removed: taken out of the event; kept only so old matches can show a name.
PlayerStatus = Literal["active", "left", "removed"]


class RosterPlayer(BaseModel):
    """One thrower in an event. ``player_id`` is what matches, throws, late
    flags and standings refer to, so a rename never moves any scores."""

    player_id: str
    name: str
    status: PlayerStatus = "active"
    former_names: list[str] = []


class LateUpdate(BaseModel):
    late: bool


class SwissConfigUpdate(BaseModel):
    swiss_matches_per_player: int = Field(ge=1, le=20)
    swiss_rounds_per_match: int = Field(ge=1, le=10)
    pairing_style: Optional[PairingStyle] = None


class SwissStanding(BaseModel):
    player: str
    # None on standings saved before match records existed: generate them again
    match_wins: Optional[float] = None
    points: int = 0
    rounds_won: int = 0
    highest_round: int = 0
    matches_played: int = 0
    # Strength of Schedule: opponents' match wins added up (the last IATF tiebreak); None as for match_wins
    strength_of_schedule: Optional[float] = Field(
        default=None,
        validation_alias=AliasChoices("strength_of_schedule", "strength"),
    )
    # Rounds the opponent took (a level Round is neither won nor lost); the last Urban tiebreak
    rounds_lost: int = 0
    # Opponents' Rounds Won: the Rounds won by the Player's Pool Play opponents, added up
    opponents_rounds_won: int = 0


class BracketGenerate(BaseModel):
    rounds_per_match: int = Field(default=3, ge=1, le=10)
    # Top of the standings that go through; omitted: the event's bracket_size (else everyone)
    players: Optional[int] = Field(default=None, ge=2, le=128)
    # Quarterfinals, semifinals and final; omitted: the event's setting (else rounds_per_match)
    finals_rounds_per_match: Optional[int] = Field(default=None, ge=1, le=10)


class Event(BaseModel):
    event_id: str
    event_type: EventType = "standard"
    event_name: Optional[str] = None
    players: list[str] = []  # names of the active players, derived from roster
    roster: list[RosterPlayer] = []
    roster_version: Optional[int] = None
    late_players: list[str] = []  # player ids
    created_by: Optional[str] = None
    # The id of the user (venue account) the event belongs to: whose floor it
    # is on. Only that account can see or change the event.
    owner: Optional[str] = None
    source: Literal["manual", "checkfront", "tripworks", "booking"] = "manual"
    # The booking system name staff typed, when the event was imported
    booking_system: Optional[str] = None
    checkfront_booking_id: Optional[str] = None
    checkfront_booking_code: Optional[str] = None
    checkfront_session_key: Optional[str] = None
    checkfront_booking_ids: list[str] = []
    checkfront_item_skus: list[str] = []
    checkfront_qty: int = 1
    # Set when the Event's Booking is cancelled in Checkfront (Booking cancelled);
    # for Bookings merged into one Event, once every one of them is cancelled
    booking_cancelled_at: Optional[datetime] = None
    # Which of the Bookings merged into the Event are cancelled in Checkfront
    checkfront_cancelled_booking_ids: list[str] = []
    suggested_arena_count: int = 1
    suggested_arena_ids: list[str] = []
    arena_ids: list[str] = []
    start_timestamp: Optional[datetime] = None
    timestamp: datetime
    pairing_style: PairingStyle = "round_robin"
    swiss_matches_per_player: int = 2
    swiss_rounds_per_match: int = STORED_ROUNDS_PER_MATCH
    swiss_generated_at: Optional[datetime] = None
    # Swiss: the round paired most recently (0 before the first, and for round robin)
    swiss_round: int = 0
    swiss_standings: Optional[list[SwissStanding]] = None
    standings_generated_at: Optional[datetime] = None
    # Swiss Tournament: when its first Pool Play Throw came in (see players_locked)
    players_locked_at: Optional[datetime] = None
    bracket_rounds_per_match: int = 3
    # How many of the top of the standings make the bracket; None: everyone
    bracket_size: Optional[int] = None
    # Scoring options (see EventCreate)
    tiebreakers: bool = True
    out_of_reach: bool = False
    play_all_rounds: bool = True
    finals_rounds_per_match: Optional[int] = None
    # Every Match in the Event gets it; an Event stored without one is IATF
    ruleset: Ruleset = DEFAULT_RULESET
    bracket_generated_at: Optional[datetime] = None
    is_locked: bool = False
    locked_by: Optional[str] = None
    locked_at: Optional[datetime] = None
    is_finished: bool = False
    finished_at: Optional[datetime] = None

    @model_validator(mode="before")
    @classmethod
    def _defaults_by_type(cls, data):
        """Events stored before event types existed read back as standard, and
        an event stored without a pairing style gets its own type's default."""
        if isinstance(data, dict):
            data = dict(data)
            if data.get("event_type") is None:
                data["event_type"] = "standard"
            if data.get("pairing_style") is None:
                data["pairing_style"] = default_pairing_style(data["event_type"])
            # Events stored before players had ids: their matches and throws
            # refer to players by name, so the name is the id.
            if not data.get("roster"):
                data["roster"] = [
                    {"player_id": name, "name": name} for name in dict.fromkeys(data.get("players") or [])
                ]
        return data

    @computed_field
    @property
    def closed_to_new_players(self) -> bool:
        """A Swiss Tournament takes nobody new once Swiss Round 1 has a Throw."""
        return (
            self.event_type == "tournament" and self.pairing_style == "swiss" and self.players_locked_at is not None
        )

    @computed_field
    @property
    def players_locked(self) -> bool:
        """Nobody can be added, leave early, be removed or be brought back. Holds
        while Pool Play's scores are not generated: editing a score after Generate
        Scores leaves the Players unlocked, pairing more Matches locks them again."""
        return self.closed_to_new_players and self.standings_generated_at is None

    def booking_ids(self) -> list[str]:
        """The Bookings the Event was made from: several when a session's were merged."""
        return list(dict.fromkeys(b for b in (self.checkfront_booking_id, *self.checkfront_booking_ids) if b))

    def player_ids(self, *statuses: PlayerStatus) -> list[str]:
        """Ids of the players with one of ``statuses`` (default: active)."""
        wanted = statuses or ("active",)
        return [p.player_id for p in self.roster if p.status in wanted]
