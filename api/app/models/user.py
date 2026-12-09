from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class User(BaseModel):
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
    registration_token: str


class UserGet(BaseModel):
    user_id: str
    user_name: Optional[str]
    email: Optional[str]


class UserDelete(BaseModel):
    user_id: str
    user_name: str
    email: str