"""Writing a Round's Throw while another Client may take the Match over.

The Lock is on the Match and a Throw is a document of its own, and a standalone
MongoDB has no transaction over both. So each write is made, then the Lock is
read again: a Client that lost it meanwhile has its write undone and gets the
usual 423. Each write is stamped with its own id, and only a Throw still
carrying that stamp is undone, never one changed since.

A Tie Breaker Throw is on the Match itself, so its write checks the Lock
(``MatchRepository.add_tie_breaker_throw``)."""
import uuid
from collections.abc import Awaitable, Callable

from app.db.mongo import MongoClient
from app.logger import get_logger
from app.models.throw import Throw, ThrowEdit, ThrowSubmit
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.match_guards import get_match_or_404, require_score_writer
from app.services.match_results import update_match_winner

logger = get_logger(__name__)


async def _undo_unless_held(
    mongo_client: MongoClient, match_id: str, holder: str, undo: Callable[[], Awaitable[None]],
) -> None:
    """Undo a write just made, and refuse it, unless ``holder`` may still
    change the Match's scores (``require_score_writer``)."""
    match_repo = MatchRepository(mongo_client)
    try:
        require_score_writer(await get_match_or_404(match_repo, match_id), holder)
    except Exception:
        await undo()
        logger.info("Undid a Throw write in match %s: %s no longer holds it", match_id, holder)
        # The new holder may have finished the Match with the write still in
        match = await match_repo.get_match(match_id)
        if match and match.is_finished:
            await update_match_winner(mongo_client, match_id)
        raise


async def submit(mongo_client: MongoClient, throw: ThrowSubmit, holder: str) -> str:
    """Store a new Throw; returns its id. One already stored (a retry) is left
    as it is, whoever holds the Lock by now."""
    repo = ThrowRepository(mongo_client)
    write_id = str(uuid.uuid4())
    stored = await repo.submit_throw(throw, write_id)
    if stored["created"]:
        await _undo_unless_held(
            mongo_client, throw.match_id, holder, lambda: repo.delete_written(stored["throw_id"], write_id),
        )
    return stored["throw_id"]


async def edit(
    mongo_client: MongoClient, match_id: str, throw_id: str, new_score: ThrowEdit, holder: str,
) -> Throw | None:
    """Replace a Throw's score. None if it is gone."""
    repo = ThrowRepository(mongo_client)
    write_id = str(uuid.uuid4())
    before = await repo.edit_throw(throw_id, new_score, write_id)
    if before is None:
        return None
    await _undo_unless_held(mongo_client, match_id, holder, lambda: repo.put_back(before, write_id))
    return Throw(**{**before, **new_score.model_dump()})


async def delete(mongo_client: MongoClient, match_id: str, throw_id: str, holder: str) -> bool:
    """Delete a Throw. False if it is gone."""
    repo = ThrowRepository(mongo_client)
    write_id = str(uuid.uuid4())
    before = await repo.start_delete(throw_id, write_id)
    if before is None:
        return False
    await _undo_unless_held(mongo_client, match_id, holder, lambda: repo.put_back(before, write_id))
    await repo.delete_written(throw_id, write_id)
    return True
