"""Changes to an event's roster, as pure functions.

Each takes the roster (a list of ``RosterPlayer``) and the late player ids,
changes them in place, and raises a domain error if the change is not allowed.
"""
import uuid

from app.models.event import RosterPlayer
from app.services.errors import ConflictError, NotFoundError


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


def _named(roster: list[RosterPlayer], name: str) -> RosterPlayer | None:
    key = name.casefold()
    return next((p for p in roster if p.status != "removed" and p.name.casefold() == key), None)


def _clean(name: str) -> str:
    clean = name.strip()
    if not clean:
        raise ConflictError("Player name is required")
    return clean


def add(roster: list[RosterPlayer], name: str) -> None:
    """Add a thrower. Adding the name of someone who left early brings them
    back under their old id, so their scores are theirs again."""
    clean = _clean(name)
    existing = _named(roster, clean)
    if existing is None:
        roster.append(new_player(clean))
    elif existing.status == "left":
        existing.status = "active"
    else:
        raise ConflictError("Player is already in the event")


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
