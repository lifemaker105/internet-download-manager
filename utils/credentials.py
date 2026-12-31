"""Protect persisted request headers with the installation's Fernet key."""
import logging
import os
from typing import Optional

from cryptography.fernet import Fernet

from .paths import data_path

log = logging.getLogger(__name__)

try:
    import keyring
except ImportError:
    keyring = None

HAS_KEYRING = keyring is not None


class CredentialStore:
    # Keep the existing OS key alias so historical header blobs remain readable.
    SERVICE_NAME = "IDM-InternetDownloadManager"
    LOCAL_KEY_ALIAS = "__local_fernet_key__"
    CREDENTIALS_DIR = data_path("credentials")
    KEY_FILE = CREDENTIALS_DIR / "fernet.key"

    def __init__(self, prefer_keyring: bool = True):
        """
        Args:
            prefer_keyring: If True, try OS keyring first before fallback.
        """
        self.prefer_keyring = prefer_keyring and HAS_KEYRING
        self._keyring_available = False

        if self.prefer_keyring:
            try:
                # Test keyring availability
                keyring.get_keyring()
                self._keyring_available = True
                log.debug("OS keyring detected and available")
            except Exception as e:
                log.debug("Keyring unavailable, using encrypted local storage: %s", e)
                self._keyring_available = False

        # Ensure local storage directory exists
        self.CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
        # Restrict permissions to owner only
        try:
            os.chmod(self.CREDENTIALS_DIR, 0o700)
        except Exception:
            pass

    def _get_fernet(self) -> Optional[Fernet]:
        """Get Fernet instance backed by keyring or local key file."""
        key = self._load_or_create_local_key()
        if not key:
            return None
        try:
            return Fernet(key)
        except Exception as exc:
            log.error("Invalid local encryption key material: %s", exc)
            return None

    def _load_or_create_local_key(self) -> Optional[bytes]:
        """Load local encryption key from keyring first, then key file fallback."""
        # Prefer OS keyring for key material storage when available.
        if self._keyring_available:
            try:
                encoded = keyring.get_password(self.SERVICE_NAME, self.LOCAL_KEY_ALIAS)
                if encoded:
                    return encoded.encode("ascii")
            except Exception as exc:
                log.debug("Could not read local crypto key from keyring: %s", exc)

        try:
            if self.KEY_FILE.exists():
                raw = self.KEY_FILE.read_bytes().strip()
                if raw:
                    return raw
        except Exception as exc:
            log.warning("Failed reading local key file: %s", exc)

        try:
            key = Fernet.generate_key()

            stored_in_keyring = False
            if self._keyring_available:
                try:
                    keyring.set_password(
                        self.SERVICE_NAME,
                        self.LOCAL_KEY_ALIAS,
                        key.decode("ascii"),
                    )
                    stored_in_keyring = True
                except Exception as exc:
                    log.warning("Failed persisting local crypto key to keyring: %s", exc)

            if not stored_in_keyring:
                fd = os.open(self.KEY_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(key)

            return key
        except Exception as exc:
            log.error("Failed creating local encryption key: %s", exc)
            return None

    def encrypt_local_value(self, plaintext: str) -> Optional[str]:
        """Encrypt plaintext with local Fernet key and return token."""
        fernet = self._get_fernet()
        if fernet is None:
            return None
        try:
            return fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        except Exception:
            return None

    def decrypt_local_value(self, token: str) -> Optional[str]:
        """Decrypt local Fernet token and return plaintext."""
        fernet = self._get_fernet()
        if fernet is None:
            return None
        try:
            return fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except Exception:
            return None


# Global instance
_store: Optional[CredentialStore] = None


def get_credential_store() -> CredentialStore:
    """Get or create the global credential store instance."""
    global _store
    if _store is None:
        _store = CredentialStore()
    return _store


def encrypt_secret(plaintext: str) -> Optional[str]:
    """Encrypt a sensitive value using the shared local credential key."""
    return get_credential_store().encrypt_local_value(plaintext)


def decrypt_secret(token: str) -> Optional[str]:
    """Decrypt a sensitive value previously encrypted with encrypt_secret()."""
    return get_credential_store().decrypt_local_value(token)
