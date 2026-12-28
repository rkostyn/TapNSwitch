"""Refuse to start production on settings that would leave it open."""
from app.settings import Settings

# What deploy/.env.example shipped before its secrets were left empty.
_EXAMPLE_VALUES = frozenset({"", "changeme"})


class UnsafeProductionSettings(RuntimeError):
    """Production can't start; the message names the settings, never their values."""


def check_production_settings(settings: Settings) -> None:
    """Raise when production has an empty or example secret, or no allowed origins."""
    if not settings.is_production:
        return
    secrets = {
        "INITIAL_ADMIN_PASSWORD": settings.initial_admin_password,
        "MONGO_PASSWORD (the password in MONGODB_URI)": settings.mongo_password,
        "REDIS_PASSWORD (the password in REDIS_URI)": settings.redis_password,
        "SECRETS_KEY": settings.secrets_key,
    }
    problems = [f"{name} is empty or an example value"
                for name, value in secrets.items() if value.strip() in _EXAMPLE_VALUES]
    if settings.cors_origin_list:
        if None in settings.production_origins:
            problems.append("CORS_ORIGINS must list full http(s) origins, with no wildcard")
    elif None in settings.production_origins:
        problems.append("CORS_ORIGINS is empty and APP_URL is not a full http(s) address")
    elif not settings.production_origins:
        problems.append("CORS_ORIGINS and APP_URL are both empty")
    if problems:
        raise UnsafeProductionSettings(
            "Refusing to start in production: " + "; ".join(problems)
            + ". Set ENV=development for a local run."
        )
