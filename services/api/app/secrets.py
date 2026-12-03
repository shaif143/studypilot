"""Provider API keys entered in the desktop app.

The hosted deployment gets its keys from the operator's environment and
nothing here applies to it. The desktop app has no environment to speak of —
nobody launches a packaged `.app` with variables set — so the key the user
types into Settings has to live on this Mac. It lives in the **macOS
Keychain**: encrypted at rest, unlocked with the user's login, the same store
Safari and Mail use, and readable only by this user's processes. Nothing is
written to a plain file.

Design points:

* The Keychain is reached through `keyring`, which also gives a working
  store on Linux (Secret Service) for development. Where no backend works —
  a headless CI box, a locked-down account — the module falls back to a
  file with mode 0600 in the app's data directory and says so in the log,
  rather than silently losing the key.
* At startup the stored keys are loaded into the process environment, so
  every provider keeps reading ``os.environ`` and knows nothing about this
  module. A key set through the API is written to both at once.
* Values are never returned by the API; it reports which providers have a
  key and nothing else.
* Keys are read from the environment first: a value set there wins, and is
  reported as "set by the environment" so the UI does not offer to delete it.
* A `provider_keys.json` left by an earlier build is migrated into the
  Keychain on first load and deleted.
* Everything is kept in **one** Keychain item and read **once** per launch.
  macOS decides who may read an item by the signature of the program asking,
  and asks the user for their password, item by item, when it does not
  recognise it. An earlier build kept one item per key and read each of them
  at startup and again for every status report, so a rebuilt app asked five
  times in a row before it could start. One item is at most one question.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import stat
import threading
from pathlib import Path

from app.config import Settings

log = logging.getLogger(__name__)

#: The legacy file store, kept only as a fallback and for migration.
FILENAME = "provider_keys.json"
#: Keychain service name.
SERVICE = "StudyPilot"
#: The account of the one item that holds every value, as JSON.
BUNDLE = "keys"

#: Provider key → the environment variable the provider reads.
ENV_FOR_PROVIDER: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    # The Google Cloud OAuth client the desktop identifies itself with when
    # connecting Google Drive. Not a model provider, but the same shape: a
    # value typed once in Settings, kept in the Keychain, read from the
    # environment by the code that needs it.
    "google_client_id": "GOOGLE_OAUTH_CLIENT_ID",
    "google_client_secret": "GOOGLE_OAUTH_CLIENT_SECRET",
}
#: Entries of `ENV_FOR_PROVIDER` that are credentials for an integration
#: rather than a model provider; the UI groups them separately.
INTEGRATION_KEYS = frozenset({"google_client_id", "google_client_secret"})
#: Accounts an earlier build kept as items of their own: the keys above and the
#: two encryption keys other modules store here. Moved into the bundle once.
LEGACY_ITEMS: tuple[str, ...] = (*ENV_FOR_PROVIDER, "assistant_key_cipher", "drive_token_key")


# --- the secure store ------------------------------------------------------
class _Unreadable(Exception):
    """The Keychain would not give an item up: refused, locked or failing."""


class _KeychainStore:
    """One Keychain item holding every value, read once and kept in memory.

    `backend` is the `keyring` module, or a stand-in with the same three
    functions for tests.
    """

    def __init__(self, backend=None) -> None:
        self._keyring = backend
        self._broken = False
        self._lock = threading.RLock()
        #: What the bundle holds, once it has been read.
        self._values: dict[str, str] | None = None
        #: Whether every item of an earlier build has been looked for.
        self._legacy_done = False
        #: The user would not unlock the bundle. Not asked again on every read.
        self._refused = False

    def _backend(self):
        if self._keyring is None and not self._broken:
            try:
                import keyring
                from keyring.backends.fail import Keyring as FailKeyring

                backend = keyring.get_keyring()
                if isinstance(backend, FailKeyring):
                    raise RuntimeError("no usable keyring backend")
                self._keyring = keyring
            except Exception as exc:
                self._broken = True
                log.warning("keychain_unavailable", extra={"detail": str(exc)})
        return self._keyring

    @property
    def available(self) -> bool:
        return self._backend() is not None

    @property
    def name(self) -> str:
        backend = self._backend()
        if backend is None:
            return "file"
        return type(backend.get_keyring()).__module__.rsplit(".", 1)[-1]

    # --- the Keychain itself: these are the only calls that can ask the user ---
    def _item(self, account: str) -> str | None:
        """An item's value, None when there is none, `_Unreadable` when refused."""
        try:
            return self._keyring.get_password(SERVICE, account) or None
        except Exception as exc:
            log.warning("keychain_read_failed", extra={"item": account, "detail": str(exc)})
            raise _Unreadable(account) from exc

    def _read_bundle(self) -> tuple[dict[str, str], bool]:
        raw = self._item(BUNDLE)
        if not raw:
            return {}, False
        try:
            data = json.loads(raw)
            values = {str(k): str(v) for k, v in data["values"].items() if isinstance(v, str) and v}
            return values, bool(data.get("legacy_done"))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            # Not ours to throw away: leave it, and keep nothing in it either.
            log.warning("keychain_bundle_unreadable", extra={"detail": str(exc)})
            raise _Unreadable(BUNDLE) from exc

    def _write_bundle(self, values: dict[str, str], legacy_done: bool) -> bool:
        try:
            self._keyring.set_password(
                SERVICE, BUNDLE, json.dumps({"values": values, "legacy_done": legacy_done})
            )
            return True
        except Exception as exc:
            log.warning("keychain_write_failed", extra={"detail": str(exc)})
            return False

    def _load(self, *, ask_again: bool = False) -> dict[str, str] | None:
        """The values, read from the Keychain the first time. None when refused."""
        with self._lock:
            if self._values is not None:
                return self._values
            if self._backend() is None or (self._refused and not ask_again):
                return None
            try:
                values, legacy_done = self._read_bundle()
            except _Unreadable:
                # Asked again the next time something is saved, not on every read.
                self._refused = True
                return None
            self._refused = False
            if not legacy_done:
                values, legacy_done = self._adopt_legacy(values)
            self._values, self._legacy_done = values, legacy_done
            return self._values

    def _adopt_legacy(self, values: dict[str, str]) -> tuple[dict[str, str], bool]:
        """Move an earlier build's separate items into the bundle, then delete them.

        An item the user would not unlock is left where it is and looked for
        again at the next launch.
        """
        values = dict(values)
        found: list[str] = []
        complete = True
        for account in LEGACY_ITEMS:
            if account in values:
                continue
            try:
                value = self._item(account)
            except _Unreadable:
                complete = False
                continue
            if value:
                values[account] = value
                found.append(account)
        if not found:
            # Nothing to move. The mark is written with the first value saved.
            return values, complete
        if not self._write_bundle(values, complete):
            return values, False
        for account in found:
            with contextlib.suppress(Exception):
                self._keyring.delete_password(SERVICE, account)
        log.info("keychain_items_merged", extra={"items": found})
        return values, complete

    def _change(self, account: str, value: str | None) -> bool:
        """Set or remove one value. The item is read again first, so a value
        another StudyPilot process saved since this one started is kept."""
        with self._lock:
            if self._backend() is None or self._load(ask_again=True) is None:
                # Never write over an item that could not be read.
                return False
            try:
                values, legacy_done = self._read_bundle()
            except _Unreadable:
                return False
            if value is None:
                if account not in values:
                    self._values = values
                    return True
                del values[account]
            else:
                values[account] = value
            legacy_done = legacy_done or self._legacy_done
            if not self._write_bundle(values, legacy_done):
                return False
            self._values, self._legacy_done = values, legacy_done
            return True

    # --- the interface the module uses ------------------------------------------
    def get(self, provider: str) -> str | None:
        values = self._load()
        return None if values is None else values.get(provider)

    def set(self, provider: str, value: str) -> bool:
        return self._change(provider, value)

    def delete(self, provider: str) -> None:
        self._change(provider, None)
        # An item an earlier build left behind and that could not be moved.
        if not self._legacy_done and self._backend() is not None:
            with contextlib.suppress(Exception):
                self._keyring.delete_password(SERVICE, provider)


class MemoryStore:
    """An in-process store with the same interface, for tests."""

    available = True
    name = "memory"

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, provider: str) -> str | None:
        return self.values.get(provider)

    def set(self, provider: str, value: str) -> bool:
        self.values[provider] = value
        return True

    def delete(self, provider: str) -> None:
        self.values.pop(provider, None)


#: Swapped by tests; otherwise the Keychain.
store: _KeychainStore | MemoryStore = _KeychainStore()


def storage_name() -> str:
    """Where keys are kept on this machine, for the UI and the startup log."""
    return "keychain" if store.name == "macOS" else store.name


# --- the legacy file ---------------------------------------------------------
def _path(settings: Settings) -> Path:
    return settings.data_dir / FILENAME


def _read_file(settings: Settings) -> dict[str, str]:
    path = _path(settings)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("provider_keys_unreadable", extra={"detail": str(exc)})
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v}


def _write_file(settings: Settings, keys: dict[str, str]) -> None:
    path = _path(settings)
    settings.ensure_dirs()
    if keys:
        path.write_text(json.dumps(keys, indent=2), encoding="utf-8")
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    elif path.exists():
        path.unlink()


def _migrate_file(settings: Settings) -> None:
    """Move a legacy file's keys into the Keychain and delete the file."""
    legacy = _read_file(settings)
    if not legacy or not store.available:
        return
    moved = [provider for provider, value in legacy.items() if store.set(provider, value)]
    if len(moved) == len(legacy):
        _path(settings).unlink(missing_ok=True)
        log.info("provider_keys_migrated_to_keychain", extra={"providers": moved})


def _stored(settings: Settings, provider: str) -> str | None:
    if store.available:
        return store.get(provider)
    return _read_file(settings).get(provider)


# --- the API this module presents -------------------------------------------
def load_into_environment(settings: Settings) -> list[str]:
    """Export stored keys that the environment does not already set.

    Returns the providers whose key came from the store, for the startup log.
    """
    if settings.is_hosted:
        return []
    _migrate_file(settings)
    loaded: list[str] = []
    for provider, variable in ENV_FOR_PROVIDER.items():
        if os.environ.get(variable):
            continue
        value = _stored(settings, provider)
        if value:
            os.environ[variable] = value
            loaded.append(provider)
    return loaded


def status(settings: Settings) -> dict[str, dict[str, bool]]:
    """Which providers have a key, and whether it is the environment's."""
    out: dict[str, dict[str, bool]] = {}
    for provider, variable in ENV_FOR_PROVIDER.items():
        in_env = bool(os.environ.get(variable))
        stored = not settings.is_hosted and bool(_stored(settings, provider))
        out[provider] = {
            "configured": in_env or stored,
            # True when the value was set outside the app and cannot be
            # removed from inside it.
            "from_environment": in_env and not stored,
        }
    return out


def set_key(settings: Settings, provider: str, value: str) -> None:
    variable = ENV_FOR_PROVIDER[provider]
    value = value.strip()
    if not value:
        raise ValueError("The key is empty.")
    if any(ch.isspace() for ch in value):
        raise ValueError("The key contains whitespace; check that it was copied whole.")
    if not store.set(provider, value):
        keys = _read_file(settings)
        keys[provider] = value
        _write_file(settings, keys)
    os.environ[variable] = value
    _forget_cached_providers()


def delete_key(settings: Settings, provider: str) -> None:
    variable = ENV_FOR_PROVIDER[provider]
    had = _stored(settings, provider) is not None
    store.delete(provider)
    keys = _read_file(settings)
    if provider in keys:
        del keys[provider]
        _write_file(settings, keys)
    if had:
        # Only drop the environment value if it was ours to set.
        os.environ.pop(variable, None)
    _forget_cached_providers()


def _forget_cached_providers() -> None:
    """Providers capture the key at construction; make the next use rebuild."""
    from app.models.llm import cached_llm

    cached_llm.cache_clear()


# --- opaque secrets that are not provider keys ---------------------------------
def get_secret(settings: Settings, name: str) -> str | None:
    """A stored value that is not a provider key (e.g. an encryption key)."""
    return _stored(settings, name)


def set_secret(settings: Settings, name: str, value: str) -> None:
    if not store.set(name, value):
        keys = _read_file(settings)
        keys[name] = value
        _write_file(settings, keys)


def delete_secret(settings: Settings, name: str) -> None:
    store.delete(name)
    keys = _read_file(settings)
    if name in keys:
        del keys[name]
        _write_file(settings, keys)
