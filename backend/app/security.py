import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.collectors.network import normalize_address
from app.config import get_settings


@lru_cache
def _fernet() -> Fernet:
    settings = get_settings()
    secret = settings.app_encryption_key
    try:
        if secret and secret.get_secret_value():
            key = secret.get_secret_value().encode("ascii")
        else:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            key_file = settings.data_dir / "encryption.key"
            try:
                descriptor = os.open(
                    key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                )
            except FileExistsError:
                key = key_file.read_bytes()
            else:
                key = Fernet.generate_key()
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(key)
                    handle.flush()
                    os.fsync(handle.fileno())
        return Fernet(key)
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError(
            "APP_ENCRYPTION_KEY or the persisted encryption.key must be a valid Fernet key"
        ) from exc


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
