"""Image routes: authentication, ownership and safe file handling (spec section 6).

An image asset id appears in chat transcripts, so it is effectively public
within a workspace. Every assertion here is about who may turn that id into
bytes, and about the endpoints refusing to invent an image they cannot produce.
"""

import base64
import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.routers import image_router
from backend.services.security_service import get_current_user
from backend.services.storage_service import ConversationStore

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/4D/2gAAAAAASUVORK5CYII="
)

OWNER = {"id": "user-owner", "email": "owner@example.test", "role": "analyst", "is_active": True}
STRANGER = {"id": "user-stranger", "email": "other@example.test", "role": "analyst", "is_active": True}
ADMIN = {"id": "user-admin", "email": "admin@example.test", "role": "admin", "is_active": True}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A client, a throwaway store, and asset directories under ``tmp_path``."""
    store = ConversationStore(path=str(tmp_path / "assets.db"))
    generated = tmp_path / "generated"
    annotated = tmp_path / "annotated"
    monkeypatch.setattr(
        image_router,
        "settings",
        dataclasses.replace(
            settings,
            generated_image_dir=str(generated),
            annotated_image_dir=str(annotated),
            image_generation_provider="none",
        ),
    )
    monkeypatch.setattr(image_router, "storage", store)

    actor = {"user": OWNER}
    app.dependency_overrides[get_current_user] = lambda: actor["user"]
    client = TestClient(app)

    def make_asset(kind: str = "generated", **overrides) -> dict:
        root = generated if kind == "generated" else annotated
        root.mkdir(parents=True, exist_ok=True)
        target = root / f"{kind}-sample.png"
        target.write_bytes(PNG_BYTES)
        fields = {
            "kind": kind,
            "filename": target.name,
            "path": str(target),
            "user_id": OWNER["id"],
            "prompt": "a sample",
        }
        fields.update(overrides)
        return store.create_image_asset(**fields)

    yield SimpleNamespace(client=client, store=store, make_asset=make_asset, actor=actor, tmp=tmp_path)
    app.dependency_overrides.clear()


def test_owner_downloads_their_asset(world):
    asset = world.make_asset()

    response = world.client.get(f"/images/assets/{asset['asset_id']}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG_BYTES


def test_another_users_asset_is_forbidden(world):
    asset = world.make_asset()
    world.actor["user"] = STRANGER

    assert world.client.get(f"/images/assets/{asset['asset_id']}").status_code == 403


def test_administrator_may_retrieve_another_users_asset(world):
    asset = world.make_asset()
    world.actor["user"] = ADMIN

    assert world.client.get(f"/images/assets/{asset['asset_id']}").status_code == 200


def test_unknown_asset_is_not_found(world):
    assert world.client.get("/images/assets/does-not-exist").status_code == 404


def test_asset_path_outside_the_asset_directories_is_refused(world):
    outside = world.tmp / "private.png"
    outside.write_bytes(PNG_BYTES)
    asset = world.make_asset(path=str(outside))

    assert world.client.get(f"/images/assets/{asset['asset_id']}").status_code == 404


def test_deleted_file_on_disk_is_not_found(world):
    asset = world.make_asset()
    Path(asset["path"]).unlink()

    assert world.client.get(f"/images/assets/{asset['asset_id']}").status_code == 404


def test_assets_require_authentication(world):
    asset = world.make_asset()
    app.dependency_overrides.clear()

    assert world.client.get(f"/images/assets/{asset['asset_id']}").status_code == 401


def test_generate_without_a_provider_explains_the_configuration(world):
    response = world.client.post("/images/generate", json={"prompt": "an enterprise RAG architecture"})

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "IMAGE_GENERATION_PROVIDER" in detail
    assert "pollinations" in detail


def test_annotate_a_missing_source_is_a_not_found(world):
    response = world.client.post("/images/annotate", json={"filename": "nope.png", "target": "Engineering"})

    assert response.status_code == 404
    assert "nope.png" in response.json()["detail"]


def test_status_reports_both_capabilities(world):
    response = world.client.get("/images/status")

    assert response.status_code == 200
    body = response.json()
    assert body["generation"]["available"] is False
    assert "openai_images" in body["generation"]["supported"]
    assert "output_dir" in body["annotation"]


def test_requests_are_validated_before_any_work(world):
    assert world.client.post("/images/generate", json={"prompt": "  "}).status_code == 422
    assert world.client.post("/images/annotate", json={"filename": "a.png"}).status_code == 422
