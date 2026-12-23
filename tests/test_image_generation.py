"""Image generation service and its cache guardrail (RAG1 spec sections 2 and 8).

The behaviour under test is the honest one: with no provider configured the
assistant says what is missing and produces nothing, rather than returning a
paragraph and calling it an image.
"""

import base64
import dataclasses
from pathlib import Path

import pytest

from backend.config import settings
from backend.services import image_generation_service as gen
from backend.services.storage_service import ConversationStore

# A 1x1 PNG: real image bytes, so the whole write-and-register path is exercised.
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/4D/2gAAAAAASUVORK5CYII="
)


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Patchable settings for the generation module plus a throwaway asset store."""
    import types

    store = ConversationStore(path=str(tmp_path / "assets.db"))
    monkeypatch.setattr("backend.services.storage_service.storage", store)
    generated = tmp_path / "generated"

    def configure(**overrides):
        patched = dataclasses.replace(
            settings,
            generated_image_dir=str(generated),
            image_generation_max_edge=2048,
            image_generation_timeout_seconds=30,
            **overrides,
        )
        monkeypatch.setattr(gen, "settings", patched)
        return patched

    env = types.SimpleNamespace(configure=configure, store=store)
    env.settings = configure(image_generation_provider="none")
    return env


def test_unconfigured_provider_reports_the_configuration_path(env):
    with pytest.raises(gen.ImageGenerationError) as excinfo:
        gen.generate_image("an enterprise RAG architecture")

    assert excinfo.value.code == gen.NOT_CONFIGURED
    message = str(excinfo.value)
    assert "IMAGE_GENERATION_PROVIDER" in message
    for provider in gen.SUPPORTED_PROVIDERS:
        assert provider in message


def test_unknown_provider_is_not_treated_as_available(env):
    env.configure(image_generation_provider="dall-e-magic")
    assert gen.generation_available() is False
    assert gen.configured_provider() == ""


def test_openai_provider_needs_a_key_and_model(env):
    env.configure(image_generation_provider="openai_images", image_generation_model="", image_generation_api_key=None)
    assert gen.configured_provider() == ""

    env.configure(
        image_generation_provider="openai_images",
        image_generation_model="dall-e-3",
        image_generation_api_key="not-a-real-key",
    )
    assert gen.configured_provider() == "openai_images"


def test_requested_size_beyond_the_limit_is_rejected(env):
    with pytest.raises(gen.ImageGenerationError) as excinfo:
        gen.parse_size("4096x4096")
    assert "IMAGE_GENERATION_MAX_EDGE" in str(excinfo.value)

    assert gen.parse_size("1024x512") == (1024, 512)
    assert gen.parse_size(" 800 X 600 ") == (800, 600)


def test_malformed_size_is_rejected(env):
    with pytest.raises(gen.ImageGenerationError):
        gen.parse_size("huge")


def test_generation_writes_an_owned_asset(env, monkeypatch):
    patched = env.configure(image_generation_provider="pollinations", image_generation_model="flux")
    monkeypatch.setattr(gen.PollinationsProvider, "generate", lambda self, prompt, width, height: PNG_BYTES)

    result = gen.generate_image(
        "an enterprise RAG architecture",
        user_id="user-1",
        workspace="enterprise",
        conversation_id="conv-1",
    )

    assert result["kind"] == "generated"
    assert result["url"] == f"/images/assets/{result['asset_id']}"
    assert result["caption"] == "an enterprise RAG architecture"

    asset = env.store.get_image_asset(result["asset_id"])
    stored = Path(asset["path"])
    assert stored.is_file()
    assert stored.parent == Path(patched.generated_image_dir).resolve()
    assert stored.read_bytes() == PNG_BYTES
    assert asset["user_id"] == "user-1"
    assert asset["workspace"] == "enterprise"
    assert asset["conversation_id"] == "conv-1"
    assert asset["metadata"]["provider"] == "pollinations"


def test_provider_failure_is_reported_not_swallowed(env, monkeypatch):
    env.configure(image_generation_provider="pollinations")

    def boom(self, prompt, width, height):
        raise gen.ImageGenerationError("provider returned HTTP 503", code=gen.PROVIDER_FAILED)

    monkeypatch.setattr(gen.PollinationsProvider, "generate", boom)
    with pytest.raises(gen.ImageGenerationError) as excinfo:
        gen.generate_image("anything")
    assert excinfo.value.code == gen.PROVIDER_FAILED
    assert env.store.list_image_assets() == []


def test_size_is_snapped_to_the_nearest_supported_value():
    assert gen._nearest(gen._OPENAI_SIZES, 1000, 1500) == "1024x1536"
    assert gen._nearest(gen._OPENAI_SIZES, 500, 500) == "512x512"


def test_image_requests_never_come_from_the_text_answer_cache(monkeypatch):
    from backend.services import semantic_cache as cache_module

    monkeypatch.setattr(
        cache_module,
        "settings",
        dataclasses.replace(settings, semantic_cache_enabled=True),
    )

    assert cache_module.is_cacheable("Generate a new image of an enterprise RAG architecture.") is False
    assert cache_module.is_cacheable("Show the floor plan and highlight the Engineering section.") is False
    assert cache_module.is_cacheable("Explain the enterprise RAG architecture with the image.") is False
    assert cache_module.is_cacheable("What is our company leave policy?") is True


def test_status_exposes_supported_providers(env):
    status = gen.status()
    assert status["available"] is False
    assert status["message"]
    assert "pollinations" in status["supported"]
