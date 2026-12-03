"""Keys typed into the desktop app, and the user's choice of provider.

The desktop app has no environment to configure, so the key the user enters
is kept on the Mac — in the Keychain. These pin the properties that make
that safe: values never come back out of the API, the environment wins when
it already holds a key, a legacy plain file is migrated into the store and
deleted, the file fallback is private when no store exists, and a hosted
deployment refuses the whole feature. The Keychain itself is replaced by an
in-memory store here: the subject is the module's behaviour, not macOS.
"""

from __future__ import annotations

import os
import stat

import pytest
from fastapi.testclient import TestClient

from app import secrets
from app.config import Settings


@pytest.fixture(autouse=True)
def _memory_keychain(monkeypatch):
    for variable in secrets.ENV_FOR_PROVIDER.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(secrets, "store", secrets.MemoryStore())


def test_a_stored_key_goes_to_the_store_not_a_file_and_loads_at_startup(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    secrets.set_key(settings, "anthropic", "sk-ant-test-value-0000")

    assert not (tmp_path / secrets.FILENAME).exists()
    assert secrets.store.get("anthropic") == "sk-ant-test-value-0000"
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-test-value-0000"

    # A fresh process: nothing in the environment, the store is the source.
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert secrets.load_into_environment(settings) == ["anthropic"]
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-test-value-0000"


def test_the_environment_wins_and_is_reported_as_not_removable(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "from-the-shell")
    secrets.set_key(settings, "anthropic", "sk-ant-store")

    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert secrets.load_into_environment(settings) == ["anthropic"]
    assert os.environ["GEMINI_API_KEY"] == "from-the-shell"
    report = secrets.status(settings)
    assert report["gemini"] == {"configured": True, "from_environment": True}
    assert report["anthropic"] == {"configured": True, "from_environment": False}


def test_deleting_a_key_removes_it_everywhere(tmp_path):
    settings = Settings(data_dir=tmp_path)
    secrets.set_key(settings, "gemini", "gm-test-value-00000000")
    secrets.delete_key(settings, "gemini")
    assert "GEMINI_API_KEY" not in os.environ
    assert secrets.store.get("gemini") is None
    assert secrets.status(settings)["gemini"]["configured"] is False


def test_deleting_never_drops_a_key_the_environment_set(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")
    secrets.delete_key(settings, "anthropic")
    assert os.environ["ANTHROPIC_API_KEY"] == "from-the-shell"


def test_a_key_with_whitespace_is_refused(tmp_path):
    with pytest.raises(ValueError, match="whitespace"):
        secrets.set_key(Settings(data_dir=tmp_path), "anthropic", "sk-ant pasted badly")


def test_a_legacy_file_is_migrated_into_the_store_and_deleted(tmp_path):
    settings = Settings(data_dir=tmp_path)
    legacy = tmp_path / secrets.FILENAME
    legacy.write_text('{"anthropic": "sk-ant-from-old-file"}')
    assert secrets.load_into_environment(settings) == ["anthropic"]
    assert secrets.store.get("anthropic") == "sk-ant-from-old-file"
    assert not legacy.exists()
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-from-old-file"


class _NoStore:
    available = False
    name = "file"

    def get(self, provider):
        return None

    def set(self, provider, value):
        return False

    def delete(self, provider):
        return None


def test_without_a_store_the_file_fallback_is_private(tmp_path, monkeypatch):
    monkeypatch.setattr(secrets, "store", _NoStore())
    settings = Settings(data_dir=tmp_path)
    secrets.set_key(settings, "anthropic", "sk-ant-fallback-000")
    path = tmp_path / secrets.FILENAME
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert secrets.status(settings)["anthropic"]["configured"] is True
    assert secrets.storage_name() == "file"
    secrets.delete_key(settings, "anthropic")
    assert not path.exists()


def test_hosted_mode_never_reads_the_store(tmp_path):
    hosted = Settings(data_dir=tmp_path, deployment_mode="hosted", jwt_secret="x" * 40)
    secrets.store.set("anthropic", "sk-ant-should-be-ignored")
    assert secrets.load_into_environment(hosted) == []
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert secrets.status(hosted)["anthropic"]["configured"] is False


# --- through the API --------------------------------------------------------
def test_the_api_reports_status_and_storage_but_never_the_value(client: TestClient):
    response = client.post("/api/keys/anthropic", json={"key": "sk-ant-api-test-000000"})
    assert response.status_code == 200
    body = response.json()
    assert body["editable"] is True
    assert body["storage"] == "memory"
    anthropic = next(k for k in body["keys"] if k["provider"] == "anthropic")
    assert anthropic["configured"] is True
    assert "sk-ant" not in response.text

    listing = client.get("/api/keys").json()
    assert "sk-ant" not in str(listing)

    # The provider now reports itself available, so the UI can offer it.
    providers = client.get("/api/providers").json()
    assert next(p for p in providers["llm"] if p["key"] == "anthropic")["available"] is True

    client.delete("/api/keys/anthropic")
    providers = client.get("/api/providers").json()
    assert next(p for p in providers["llm"] if p["key"] == "anthropic")["available"] is False


def test_an_unknown_provider_is_404(client: TestClient):
    assert client.post("/api/keys/mistral", json={"key": "sk-whatever-000"}).status_code == 404


def test_the_user_can_choose_the_active_provider(client: TestClient):
    before = client.get("/api/providers").json()["active_llm"]
    assert before == "extractive"

    updated = client.patch("/api/settings", json={"preferred_llm_provider": "ollama"})
    assert updated.status_code == 200
    assert updated.json()["preferred_llm_provider"] == "ollama"
    assert client.get("/api/providers").json()["active_llm"] == "ollama"

    # Clearing it returns to the installation default.
    client.patch("/api/settings", json={"preferred_llm_provider": ""})
    assert client.get("/api/providers").json()["active_llm"] == "extractive"


def test_hosted_api_refuses_key_entry(tmp_path):
    """On a hosted deployment the keys are the operator's; the routes say so."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import routes_settings

    hosted = Settings(data_dir=tmp_path, deployment_mode="hosted", jwt_secret="x" * 40)
    context = SimpleNamespace(settings=hosted)
    assert routes_settings._keys_response(context).editable is False
    with pytest.raises(HTTPException) as refused:
        routes_settings._require_desktop(context)
    assert refused.value.status_code == 404
    assert "operator" in str(refused.value.detail)


# --- the Keychain store itself: one item, read once ---------------------------
class FakeKeychain:
    """`keyring`'s three functions over a dict, counting reads and able to refuse."""

    def __init__(self, items: dict[str, str] | None = None) -> None:
        self.items = dict(items or {})
        self.reads: list[str] = []
        self.refuse: set[str] = set()

    def get_password(self, service: str, account: str) -> str | None:
        assert service == secrets.SERVICE
        self.reads.append(account)
        if account in self.refuse:
            raise RuntimeError("Keychain Access Denied")
        return self.items.get(account)

    def set_password(self, service: str, account: str, value: str) -> None:
        if account in self.refuse:
            raise RuntimeError("Keychain Access Denied")
        self.items[account] = value

    def delete_password(self, service: str, account: str) -> None:
        del self.items[account]


def test_every_value_lives_in_one_keychain_item_that_is_read_once(tmp_path, monkeypatch):
    keychain = FakeKeychain()
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    settings = Settings(data_dir=tmp_path)
    secrets.set_key(settings, "anthropic", "sk-ant-test-value-0000")
    secrets.set_key(settings, "gemini", "gm-test-value-00000000")
    secrets.set_secret(settings, "drive_token_key", "cipher-key")
    assert set(keychain.items) == {secrets.BUNDLE}

    # The next launch: one read of one item, however often the keys are asked for.
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEY")
    keychain.reads.clear()
    assert secrets.load_into_environment(settings) == ["anthropic", "gemini"]
    for _ in range(3):
        assert secrets.status(settings)["gemini"]["configured"] is True
    assert secrets.get_secret(settings, "drive_token_key") == "cipher-key"
    assert keychain.reads == [secrets.BUNDLE]


def test_items_an_earlier_build_kept_separately_are_moved_into_the_one(tmp_path, monkeypatch):
    from app.assistant import keys
    from app.integrations import drive_import

    # The two encryption keys other modules keep here are moved as well.
    assert {keys.KEY_NAME, drive_import.TOKEN_KEY_NAME} <= set(secrets.LEGACY_ITEMS)
    assert set(secrets.ENV_FOR_PROVIDER) <= set(secrets.LEGACY_ITEMS)

    keychain = FakeKeychain({"anthropic": "sk-ant-old", "drive_token_key": "cipher-key"})
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    settings = Settings(data_dir=tmp_path)
    assert secrets.load_into_environment(settings) == ["anthropic"]
    assert set(keychain.items) == {secrets.BUNDLE}
    assert secrets.get_secret(settings, "drive_token_key") == "cipher-key"

    # Once moved they are never looked for again.
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    keychain.reads.clear()
    assert secrets.store.get("anthropic") == "sk-ant-old"
    assert keychain.reads == [secrets.BUNDLE]


def test_an_old_item_the_user_would_not_unlock_is_kept_and_tried_at_the_next_launch(
    tmp_path, monkeypatch
):
    keychain = FakeKeychain({"anthropic": "sk-ant-old", "gemini": "gm-old"})
    keychain.refuse = {"gemini"}
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    assert secrets.store.get("anthropic") == "sk-ant-old"
    assert secrets.store.get("gemini") is None
    assert keychain.items["gemini"] == "gm-old"

    keychain.refuse = set()
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    assert secrets.store.get("gemini") == "gm-old"
    assert set(keychain.items) == {secrets.BUNDLE}


def test_a_refused_keychain_is_not_asked_on_every_read_and_never_written_over(
    tmp_path, monkeypatch
):
    keychain = FakeKeychain()
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    settings = Settings(data_dir=tmp_path)
    secrets.set_key(settings, "anthropic", "sk-ant-test-value-0000")
    saved = keychain.items[secrets.BUNDLE]

    keychain.refuse = {secrets.BUNDLE}
    monkeypatch.setattr(secrets, "store", secrets._KeychainStore(keychain))
    keychain.reads.clear()
    for _ in range(4):
        assert secrets.status(settings)["anthropic"]["from_environment"] is True
    assert keychain.reads == [secrets.BUNDLE]

    # Saving asks once more; refused again, the stored keys are left alone.
    assert secrets.store.set("gemini", "gm-test-value-00000000") is False
    assert keychain.items[secrets.BUNDLE] == saved

    # Allowed, the new value joins the old one.
    keychain.refuse = set()
    assert secrets.store.set("gemini", "gm-test-value-00000000") is True
    assert secrets.store.get("anthropic") == "sk-ant-test-value-0000"


def test_a_value_another_process_saved_is_not_lost_by_a_later_save(tmp_path, monkeypatch):
    keychain = FakeKeychain()
    first = secrets._KeychainStore(keychain)
    second = secrets._KeychainStore(keychain)
    assert first.set("anthropic", "sk-ant-one") and second.get("anthropic") == "sk-ant-one"
    assert first.set("gemini", "gm-two")
    assert second.set("openai", "sk-three")
    fresh = secrets._KeychainStore(keychain)
    assert {name: fresh.get(name) for name in ("anthropic", "gemini", "openai")} == {
        "anthropic": "sk-ant-one",
        "gemini": "gm-two",
        "openai": "sk-three",
    }
    second.delete("anthropic")
    assert secrets._KeychainStore(keychain).get("anthropic") is None
