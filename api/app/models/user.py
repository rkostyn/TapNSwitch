from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class User(BaseModel):
    """A User as the API returns it: the response model of ``GET /auth/user``.

    The stored document has more fields: ``password_hash``, ``checkfront`` and
    ``booking`` (booking system credentials), ``default_ruleset`` and
    ``tv_idle_minutes``. They are left out on purpose, because a field declared
    here could be sent to the Client. Code that needs one reads the document
    with ``UserRepository.get_user_doc`` (which leaves out ``password_hash``)."""
    user_id: str
    user_name: str
    email: Optional[str]
    created_at: Optional[datetime] = None
    venue_name: Optional[str] = None
    is_admin: bool = False
    disabled: bool = False


class UserCreate(BaseModel):
    user_name: str
    email: str
    password: str


class UserGet(BaseModel):
    user_id: str
    user_name: Optional[str]
    email: Optional[str]


class UserDelete(BaseModel):
    user_id: str
    user_name: str
    email: str