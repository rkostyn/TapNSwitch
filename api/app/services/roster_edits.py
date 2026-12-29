"""Changes to an event's roster, as pure functions.

Each takes the roster (a list of ``RosterPlayer``) and the late player ids,
changes them in place, and raises a domain error if the change is not allowed.
"""
import uuid

from app.models.event import Event, RosterPlayer
from app.services.errors import ConflictError, NotFoundError


class PlayersLockedError(ConflictError):
    """The Players of a Swiss Tournament are locked (409)."""


class RemovedNameError(ConflictError):
    """The name is only a Removed Player's: Staff must say whether to bring
    them back or add someone new (409)."""

    def __init__(self, name: str, removed: list[RosterPlayer]):
        super().__init__(f"{name} was removed from this Event")
        self.removed = removed


def require_players_open(event: Event, roster: list[RosterPlayer]) -> None:
    """Refuse the change that turned ``event``'s Players into ``roster`` while
    they are locked, or once new Players can't join."""
    if event.players_locked:
        raise PlayersLockedError(
            "Players are locked from the first Throw of Swiss Round 1 until Generate Scores: "
            "nobody can be added, leave early, be removed or be brought back"
        )
    if event.closed_to_new_players and len(roster) > len(event.roster):
        raise PlayersLockedError("Swiss Round 1 has been played, so new Players can't join this Tournament")


def new_player(name: str) -> RosterPlayer:
    return RosterPlayer(player_id=str(uuid.uuid4()), name=name)


def new_roster(names: list[str]) -> list[RosterPlayer]:
    """A fresh roster, skipping blank and repeated names."""
    unique: dict[str, str] = {}
    for name in names:
        clean = name.strip()
        if clean:
            unique.setdefault(clean.casefold(), clean)
    return [new_player(name) for name in unique.values()]


def active_names(roster: list[RosterPlayer]) -> list[str]:
    return [p.name for p in roster if p.status == "active"]


def find(roster: list[RosterPlayer], player_id: str) -> RosterPlayer:
    for player in roster:
        if player.player_id == player_id and player.status != "removed":
            return player
    raise NotFoundError("Player is not in the event")


def _all_named(roster: list[RosterPlayer], name: str) -> list[RosterPlayer]:
    return [p for p in roster if p.name.casefold() == name.casefold()]


def _named(roster: list[RosterPlayer], name: str) -> RosterPlayer | None:
    return next((p for p in _all_named(roster, name) if p.status != "removed"), None)


def _clean(name: str) -> str:
    clean = name.strip()
    if not clean:
        raise ConflictError("Player name is required")
    return clean


def add(roster: list[RosterPlayer], name: str, as_new: bool = False) -> None:
    """Add a thrower. Adding the name of someone who left early brings them
    back under their old id, so their scores are theirs again. The name of a
    Removed Player is refused unless ``as_new`` (Staff said it is someone else)."""
    clean = _clean(name)
    existing = _named(roster, clean)
    if existing is None:
        if not as_new and (removed := _all_named(roster, clean)):
            raise RemovedNameError(clean, removed)
        roster.append(new_player(clean))
    elif existing.status == "left":
        existing.status = "active"
    else:
        raise ConflictError("Player is already in the event")


def bring_back(roster: list[RosterPlayer], player_id: str) -> None:
    """Return a Player who left early or was Removed, under their old id."""
    player = next((p for p in roster if p.player_id == player_id), None)
    if player is None:
        raise NotFoundError("Player is not in the event")
    if _named(roster, player.name) not in (None, player):
        raise ConflictError("Another player already has that name")
    player.status = "active"


def rename(roster: list[RosterPlayer], player_id: str, name: str) -> None:
    player = find(roster, player_id)
    clean = _clean(name)
    if _named(roster, clean) not in (None, player):
        raise ConflictError("Another player already has that name")
    if clean != player.name:
        player.former_names.append(player.name)
        player.name = clean


def depart(roster: list[RosterPlayer], late: list[str], player_id: str, status: str) -> None:
    """Mark a thrower ``left`` or ``removed``."""
    find(roster, player_id).status = status
    if player_id in late:
        late.remove(player_id)


def set_late(roster: list[RosterPlayer], late: list[str], player_id: str, is_late: bool) -> None:
    if find(roster, player_id).status != "active":
        raise ConflictError("Player has left the event")
    if is_late and player_id not in late:
        late.append(player_id)
    elif not is_late and player_id in late:
        late.remove(player_id)


def merge_imported(roster: list[RosterPlayer], names: list[str]) -> None:
    """Add imported (Checkfront) names not seen before. A name that was renamed,
    left or removed stays that way instead of being added again."""
    seen = {n.casefold() for p in roster for n in (p.name, *p.former_names)}
    for name in names:
        if name.casefold() not in seen:
            seen.add(name.casefold())
            roster.append(new_player(name))
