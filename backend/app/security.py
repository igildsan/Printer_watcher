from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.collectors.network import normalize_address
from app.config import get_settings


@lru_cache
def _fernet() -> Fernet:
    secret = get_settings().app_encryption_key
    if secret is None:
        raise RuntimeError("APP_ENCRYPTION_KEY must be set before storing secrets")
    try:
        return Fernet(secret.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("APP_ENCRYPTION_KEY must be a valid Fernet key") from exc


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise RuntimeError(
            "Stored secret cannot be decrypted; check APP_ENCRYPTION_KEY"
        ) from exc


def allowed_request_address(address: str) -> str:
    return normalize_address(address)
