import uuid
from datetime import UTC, datetime

import bcrypt
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.ruleset import Ruleset, ruleset_or_default
from app.models.user import User, UserCreate, UserDelete

logger = get_logger(__name__)

# Used for constant-time dummy comparison when user is not found
_DUMMY_HASH = bcrypt.hashpw(b"dummy", bcrypt.gensalt())


class UserRepository:
    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "users")

    async def create_user(self, user_create: UserCreate) -> User:
        collection = await self._collection()

        # Check if username or email already exists
        existing_user = await collection.find_one({
            "$or": [
                {"user_name": user_create.user_name},
                {"email": user_create.email}
            ]
        })
        if existing_user:
            logger.warning("User creation failed — username or email already exists")
            raise ValueError("Username or email already exists")

        password_hash = bcrypt.hashpw(user_create.password.encode(), bcrypt.gensalt()).decode()
        user_id = str(uuid.uuid4())
        created_at = datetime.now(UTC)

        user_doc = {
            "user_id": user_id,
            "user_name": user_create.user_name,
            "email": user_create.email,
            "password_hash": password_hash,
            "created_at": created_at,
        }
        try:
            result = await collection.insert_one(user_doc)
        except DuplicateKeyError as e:
            logger.warning("User creation failed — duplicate key conflict")
            raise ValueError("Username or email already exists") from e

        if result.inserted_id:
            logger.info("User created (id=%s)", user_id)
            return User(
                user_id=user_id,
                user_name=user_create.user_name,
                email=user_create.email,
                created_at=created_at,
            )
        else:
            logger.error("Insert returned no inserted_id (id=%s)", user_id)
            raise Exception("Failed to create user")

    async def get_user(self, user_id: str) -> User:
        collection = await self._collection()

        user_doc = await collection.find_one({"user_name": user_id})
        if user_doc:
            logger.info("User found: %s", user_id)
            return _user(user_doc)
        else:
            logger.warning("User not found: %s", user_id)
            return None

    async def delete_user(self, user_delete: UserDelete) -> bool:
        collection = await self._collection()

        result = await collection.delete_one({
            "user_id": user_delete.user_id
        })
        if result.deleted_count == 1:
            logger.info("User deleted: %s", user_delete.user_id)
            return True
        else:
            logger.warning("Delete matched no documents for user_id: %s", user_delete.user_id)
            return False

    async def verify_user_id(self, user_name: str, password: str) -> str | None:
        """The user's id if the name and password match an enabled account."""
        if not await self.verify_user(user_name, password):
            return None
        doc = await self.get_user_doc_by_name(user_name)
        return doc["user_id"] if doc else None

    async def verify_user(self, user_name: str, password: str) -> bool:
        collection = await self._collection()

        user_doc = await collection.find_one({"user_name": user_name})
        if not user_doc:
            # Always run a comparison to prevent timing-based username enumeration
            bcrypt.checkpw(password.encode(), _DUMMY_HASH)
            logger.warning("Verification failed — user not found")
            return False

        matched = bcrypt.checkpw(password.encode(), user_doc["password_hash"].encode())
        if matched and user_doc.get("disabled"):
            logger.warning("Verification failed — account disabled")
            return False
        if matched:
            logger.info("User verified")
        else:
            logger.warning("Verification failed — incorrect password")
        return matched

    async def create_user_admin(self, user_name: str, email: str, password: str, is_admin: bool = False) -> User:
        collection = await self._collection()

        existing = await collection.find_one({
            "$or": [{"user_name": user_name}, {"email": email}]
        })
        if existing:
            raise ValueError("Username or email already exists")

        password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        user_id = str(uuid.uuid4())
        created_at = datetime.now(UTC)

        user_doc = {
            "user_id": user_id,
            "user_name": user_name,
            "email": email,
            "password_hash": password_hash,
            "created_at": created_at,
            "is_admin": is_admin,
        }
        try:
            result = await collection.insert_one(user_doc)
        except DuplicateKeyError as e:
            raise ValueError("Username or email already exists") from e

        if result.inserted_id:
            logger.info("Admin created user (id=%s, is_admin=%s)", user_id, is_admin)
            return User(user_id=user_id, user_name=user_name, email=email, created_at=created_at)
        raise Exception("Failed to create user")

    async def is_admin(self, user_name: str) -> bool:
        collection = await self._collection()

        user_doc = await collection.find_one({"user_name": user_name}, {"is_admin": 1})
        return bool(user_doc and user_doc.get("is_admin"))

    async def is_active_admin(self, user_id: str) -> bool:
        """Whether ``user_id`` still exists, enabled and with admin access."""
        doc = await self.get_user_doc(user_id)
        return bool(doc and doc.get("is_admin") and not doc.get("disabled"))

    async def has_any_admin(self) -> bool:
        collection = await self._collection()

        user_doc = await collection.find_one({"is_admin": True}, {"_id": 1})
        return user_doc is not None

    async def get_user_doc(self, user_id: str) -> dict | None:
        """The stored document for ``user_id``, without the password hash."""
        collection = await self._collection()
        return await collection.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})

    async def get_user_by_id(self, user_id: str) -> User | None:
        doc = await self.get_user_doc(user_id)
        return _user(doc) if doc else None

    async def default_ruleset(self, user_id: str | None) -> Ruleset:
        """The Ruleset a new Event or Casual Match of ``user_id`` starts on; IATF when unset."""
        doc = await self.get_user_doc(user_id) if user_id else None
        return ruleset_or_default((doc or {}).get("default_ruleset"))

    async def get_user_doc_by_name(self, user_name: str) -> dict | None:
        collection = await self._collection()
        return await collection.find_one({"user_name": user_name}, {"_id": 0, "password_hash": 0})

    async def update_fields(self, user_id: str, fields: dict, unset: tuple[str, ...] = ()) -> bool:
        collection = await self._collection()
        update: dict = {"$set": fields} if fields else {}
        if unset:
            update["$unset"] = dict.fromkeys(unset, "")
        result = await collection.update_one({"user_id": user_id}, update)
        return result.matched_count == 1

    async def set_password(self, user_id: str, password: str) -> bool:
        password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        return await self.update_fields(user_id, {"password_hash": password_hash})

    async def change_password(self, user_id: str, current: str, new: str) -> bool:
        """Replace the password ``current`` with ``new``. False if ``current`` is
        wrong, or the password was reset by someone else in the meantime."""
        collection = await self._collection()
        doc = await collection.find_one({"user_id": user_id}, {"password_hash": 1})
        if not doc or not bcrypt.checkpw(current.encode(), doc["password_hash"].encode()):
            return False
        new_hash = bcrypt.hashpw(new.encode(), bcrypt.gensalt()).decode()
        result = await collection.update_one(
            {"user_id": user_id, "password_hash": doc["password_hash"]}, {"$set": {"password_hash": new_hash}},
        )
        return result.matched_count == 1

    async def count_active_admins(self) -> int:
        collection = await self._collection()
        return len([d async for d in collection.find({"is_admin": True}, {"disabled": 1}) if not d.get("disabled")])

    async def users_with_checkfront(self) -> list[dict]:
        collection = await self._collection()
        cursor = collection.find({"checkfront": {"$exists": True}}, {"_id": 0, "password_hash": 0})
        return [doc async for doc in cursor]

    async def users_with_booking(self) -> list[dict]:
        """Accounts with Checkfront credentials or a named booking system."""
        collection = await self._collection()
        cursor = collection.find(
            {"$or": [{"checkfront": {"$exists": True}}, {"booking": {"$exists": True}}]},
            {"_id": 0, "password_hash": 0},
        )
        return [doc async for doc in cursor]


def _user(doc: dict) -> User:
    return User(
        user_id=doc["user_id"],
        user_name=doc["user_name"],
        email=doc.get("email"),
        created_at=doc.get("created_at"),
        venue_name=doc.get("venue_name"),
        is_admin=bool(doc.get("is_admin")),
        disabled=bool(doc.get("disabled")),
    )
