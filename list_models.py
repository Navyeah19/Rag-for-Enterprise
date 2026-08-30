"""List models available on the local Ollama server."""

import httpx

from backend.config import settings

base_url = settings.ollama_base_url
response = httpx.get(f"{base_url}/api/tags", timeout=30)
response.raise_for_status()

for model in response.json().get("models", []):
    details = model.get("details", {})
    print(
        f"{model.get('name')}  "
        f"{model.get('size', 0) / 1_000_000:.0f} MB  "
        f"family={details.get('family', '?')}  "
        f"params={details.get('parameter_size', '?')}"
    )
