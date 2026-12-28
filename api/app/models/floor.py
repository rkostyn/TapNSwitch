"""A venue account's floor: its colored arenas and their lanes.

Arena ids (``red``) are what events are put on; lane ids (``red-1``) are what
matches are dealt onto and what a scoring iPad publishes to. Every lane also
has a UUID, which is the lane TV's deep link.
"""
import re
from typing import Optional

from pydantic import BaseModel, Field

from app.models.ruleset import Ruleset

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class FloorLane(BaseModel):
    lane_id: str
    label: str
    lane_uuid: str = ""


class FloorArena(BaseModel):
    arena_id: str
    name: str
    color: str
    text_color: str
    lanes: list[FloorLane] = []


class Floor(BaseModel):
    owner: Optional[str] = None
    venue_name: Optional[str] = None
    arenas: list[FloorArena] = []
    version: int = 0

    def arena(self, arena_id: str | None) -> FloorArena | None:
        key = (arena_id or "").strip().casefold()
        return next((a for a in self.arenas if a.arena_id == key), None)

    def lane(self, lane_id: str | None) -> tuple[FloorArena, FloorLane] | None:
        for arena in self.arenas:
            for lane in arena.lanes:
                if lane.lane_id == lane_id:
                    return arena, lane
        return None

    def lane_ids(self) -> list[str]:
        return [lane.lane_id for arena in self.arenas for lane in arena.lanes]

    def lanes_for(self, arena_ids: list[str] | None) -> list[str]:
        """The lanes of the given arenas, in that order."""
        lanes: list[str] = []
        for arena_id in arena_ids or []:
            arena = self.arena(arena_id)
            if arena:
                lanes.extend(lane.lane_id for lane in arena.lanes)
        return lanes

    def lane_label(self, lane_id: str | None) -> str:
        if not lane_id:
            return ""
        found = self.lane(lane_id)
        return f"{found[0].name} · {found[1].label}" if found else lane_id

    def normalize(self, arena_ids: list[str]) -> list[str]:
        """Clean arena ids, in order and without repeats; ValueError on unknown ones."""
        seen: list[str] = []
        unknown: list[str] = []
        for raw in arena_ids:
            key = (raw or "").strip().casefold()
            if not key:
                continue
            if not self.arena(key):
                unknown.append(raw)
            elif key not in seen:
                seen.append(key)
        if unknown:
            raise ValueError(f"Unknown arena: {', '.join(unknown)}")
        return seen

    def guess(self, *texts: str) -> list[str]:
        """Arenas whose id or name a Checkfront item name mentions."""
        blob = " ".join(text or "" for text in texts).casefold()
        return [a.arena_id for a in self.arenas if a.arena_id in blob or a.name.casefold() in blob]


class ArenaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str = Field(default="#64748b", pattern=_HEX.pattern)
    lanes: int = Field(default=2, ge=1, le=8)


class ArenaUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    color: Optional[str] = Field(default=None, pattern=_HEX.pattern)


class AccountUpdate(BaseModel):
    venue_name: Optional[str] = Field(default=None, max_length=128)
    # A lane TV goes back to "waiting for match" after this long without a
    # score; 0 never times out
    tv_idle_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    # Where a new Event and a new Casual Match start; existing ones keep theirs
    default_ruleset: Optional[Ruleset] = None


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class CheckfrontSettings(BaseModel):
    """An account's Checkfront credentials as entered in Settings."""
    api_url: str = Field(default="", max_length=512)
    # A blank key or secret keeps the stored one
    api_key: str = Field(default="", max_length=256)
    api_secret: str = Field(default="", max_length=256)
    player_field_keys: str = Field(default="", max_length=512)
    new_webhook_key: bool = False


class BookingSettings(BaseModel):
    """The booking system a venue typed, plus the API details that system needs."""
    system_name: str = Field(default="", max_length=80)
    api_url: str = Field(default="", max_length=512)
    # A blank key or secret keeps the stored one. TripWorks stores its API key as the secret.
    api_key: str = Field(default="", max_length=512)
    api_secret: str = Field(default="", max_length=512)
    player_field_keys: str = Field(default="", max_length=512)
    new_webhook_key: bool = False
