"""The default floor layout (Baltimore Urban Axes). Each venue account starts
from it and edits its own copy (``app.services.floors``).

Baltimore Urban Axes floor layout.

Keep this boring on purpose. The building has 6 colored arenas. Each arena
has 2 lanes so two people can throw at the same time during a match.

    Red      Green     Blue
    Yellow   White     Black

Staff put a Checkfront group on one or more colors. A small group usually
needs 1 arena (2 lanes). Bigger groups need more colors, matching how
Baltimore books: 4–6, 7–10, and 11–20 throwers.
"""

from dataclasses import dataclass

from app.models.floor import Floor, FloorArena, FloorLane


@dataclass(frozen=True)
class Lane:
    lane_id: str
    label: str


@dataclass(frozen=True)
class Arena:
    arena_id: str
    name: str
    color: str
    text_color: str
    lanes: tuple[Lane, Lane]


ARENAS: tuple[Arena, ...] = (
    Arena("red", "Red", "#dc2626", "#ffffff", (Lane("red-1", "Lane 1"), Lane("red-2", "Lane 2"))),
    Arena("green", "Green", "#16a34a", "#ffffff", (Lane("green-1", "Lane 1"), Lane("green-2", "Lane 2"))),
    Arena("blue", "Blue", "#2563eb", "#ffffff", (Lane("blue-1", "Lane 1"), Lane("blue-2", "Lane 2"))),
    Arena("yellow", "Yellow", "#eab308", "#111827", (Lane("yellow-1", "Lane 1"), Lane("yellow-2", "Lane 2"))),
    Arena("white", "White", "#e5e7eb", "#111827", (Lane("white-1", "Lane 1"), Lane("white-2", "Lane 2"))),
    Arena("black", "Black", "#171717", "#ffffff", (Lane("black-1", "Lane 1"), Lane("black-2", "Lane 2"))),
)

ARENA_IDS = {arena.arena_id for arena in ARENAS}
ARENA_BY_ID = {arena.arena_id: arena for arena in ARENAS}

VENUE_NAME = "Baltimore Urban Axes"


def suggested_arena_count(player_count: int) -> int:
    """How many colored arenas a group probably needs."""
    size = max(int(player_count or 0), 1)
    if size <= 6:
        return 1
    if size <= 10:
        return 2
    if size <= 20:
        return 3
    return min(6, (size + 5) // 6)


def default_floor(owner: str | None = None) -> Floor:
    """The Baltimore layout every new venue account starts from."""
    return Floor(
        owner=owner,
        arenas=[
            FloorArena(
                arena_id=arena.arena_id,
                name=arena.name,
                color=arena.color,
                text_color=arena.text_color,
                lanes=[FloorLane(lane_id=lane.lane_id, label=lane.label) for lane in arena.lanes],
            )
            for arena in ARENAS
        ],
    )


_DEFAULT = default_floor()


def guess_arena_ids(*texts: str) -> list[str]:
    """If Checkfront's item name mentions a color, hint that arena (default layout)."""
    return _DEFAULT.guess(*texts)


def lanes_for_arena_ids(arena_ids: list[str]) -> list[str]:
    """Expand occupied colors into their lanes (default layout)."""
    return _DEFAULT.lanes_for(arena_ids)


def lane_label(lane_id: str | None) -> str:
    return _DEFAULT.lane_label(lane_id)


def normalize_arena_ids(arena_ids: list[str]) -> list[str]:
    return _DEFAULT.normalize(arena_ids)
