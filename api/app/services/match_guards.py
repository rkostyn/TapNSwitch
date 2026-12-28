"""Shared checks before a match is changed."""
from app.db.mongo import MongoClient
from app.models.match import Match
from app.models.ruleset import Ruleset, throw_error
from app.models.throw import ThrowSubmit
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services.errors import InvalidError, LockedError, NotFoundError


def require_valid_throw(ruleset: Ruleset, throw: ThrowSubmit) -> None:
    """A Throw's points must be a score under its Match's ``ruleset`` (422)."""
    error = throw_error(ruleset, throw.points, bool(throw.clutch_called), bool(throw.is_drop))
    if error:
        raise InvalidError(error)


async def get_match_or_404(repo: MatchRepository, match_id: str) -> Match:
    match = await repo.get_match(match_id)
    if not match:
        raise NotFoundError("Match not found")
    return match


def _not_holder(match: Match, message: str) -> LockedError:
    """A 423 that names the Lock's holder (None: no one), as the lock route's
    does, so a Client can tell it doesn't hold the Match from any other 423."""
    return LockedError({"message": message, "locked_by": match.locked_by if match.is_locked else None})


def require_lock_holder(match: Match, holder: str) -> None:
    """Only ``holder`` may change ``match`` while it holds the Lock: a Match
    locked by another Client is refused (423). An unlocked Match is open to all."""
    if match.is_locked and match.locked_by != holder:
        raise _not_holder(match, "Match is locked by another device")  # glossary-ok: unchanged API message


def require_score_writer(match: Match, holder: str) -> None:
    """Only ``holder`` may change ``match``'s Rounds and Throws: no other
    Client holds its Lock (``require_lock_holder``), and once the Match is
    finished, ``holder`` holds its Lock itself (423). So a save still queued
    on a Client that lost the Match never lands after the Match is let go.
    A Match being removed is refused to everyone (423)."""
    if match.is_being_removed:
        raise LockedError("Match is being removed")
    require_lock_holder(match, holder)
    if match.is_finished and not (match.is_locked and match.locked_by == holder):
        raise _not_holder(match, "A finished Match is edited only on the Client holding its Lock; open the Match to edit it")


async def load_scorable_match(
    mongo_client: MongoClient,
    match_id: str,
    holder: str,
    *,
    allow_finished: bool,
) -> Match:
    """Load a match that ``holder`` (a device id or username) may score.

    Checks, in order: the match exists (404); unless ``allow_finished``, it is
    not finished (423); ``holder`` may change its scores (``require_score_writer``,
    423); its event, if any, is not finished (423).
    """
    match = await get_match_or_404(MatchRepository(mongo_client), match_id)
    if not allow_finished and match.is_finished:
        raise LockedError("Match is finished")
    require_score_writer(match, holder)
    if match.event_id:
        event = await EventRepository(mongo_client).get_event(match.event_id)
        if event and event.is_finished:
            raise LockedError("Event is finished")
    return match
