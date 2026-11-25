import os

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr

from app import security
from app.config import Settings


@pytest.fixture
def key_settings(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, data_dir=tmp_path, app_encryption_key=None)
    monkeypatch.setattr(security, "get_settings", lambda: settings)
    security._fernet.cache_clear()
    yield settings
    security._fernet.cache_clear()


def test_generated_key_survives_restart(key_settings):
    encrypted = security.encrypt_secret("private-community")
    key_file = key_settings.data_dir / "encryption.key"
    saved_key = key_file.read_bytes()
    assert Fernet(saved_key).decrypt(encrypted.encode()) == b"private-community"
    if os.name != "nt":
        assert key_file.stat().st_mode & 0o777 == 0o600
    security._fernet.cache_clear()
    assert security.decrypt_secret(encrypted) == "private-community"
    assert key_file.read_bytes() == saved_key


def test_explicit_key_preserves_existing_configuration(key_settings):
    key = Fernet.generate_key()
    key_settings.app_encryption_key = SecretStr(key.decode())
    encrypted = security.encrypt_secret("existing-secret")
    assert Fernet(key).decrypt(encrypted.encode()) == b"existing-secret"
    assert not (key_settings.data_dir / "encryption.key").exists()


def test_empty_key_uses_persistent_generated_key(key_settings):
    key_settings.app_encryption_key = SecretStr("")
    security.encrypt_secret("secret")
    assert (key_settings.data_dir / "encryption.key").exists()


@pytest.mark.parametrize("source", ["environment", "file"])
def test_invalid_key_fails_without_replacing_it(key_settings, source):
    key_file = key_settings.data_dir / "encryption.key"
    if source == "environment":
        key_settings.app_encryption_key = SecretStr("invalid")
    else:
        key_file.write_text("invalid")
    with pytest.raises(RuntimeError, match="valid Fernet key"):
        security.encrypt_secret("secret")
    if source == "file":
        assert key_file.read_text() == "invalid"
    else:
        assert not key_file.exists()
