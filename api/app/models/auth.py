
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints


class RegisterRequest(BaseModel):
    # No colon: sign-in sends "username:password" and splits at the first one
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=32, pattern="^[^:]*$")]
    password: str = Field(min_length=10, max_length=128)
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254)]
    invite: str = Field(max_length=128)

class RegisterResponse(BaseModel):
    user_id: str
    username: str
    email: str

class LoginRequest(BaseModel):
    credentials: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 604800