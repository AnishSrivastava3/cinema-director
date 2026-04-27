#!/opt/homebrew/bin/python3
"""
Nano Banana image generation integration.
Runs in mock mode when USE_MOCK_IMAGES=true or NANO_BANANA_API_KEY is not set.
Mock mode produces a placeholder URL instead of a real image.

NOTE: Real API implementation is pending receipt of Nano Banana API documentation.
The interface below is designed to be drop-in-replaced once API docs are received.
"""

import os
import time
import uuid
from pathlib import Path


class NanoBananaError(Exception):
    pass


def generate_image(
    prompt: str,
    negative_prompt: str = "",
    shot_id: str = "",
    verbose: bool = False,
) -> str:
    """
    Generate an image from a prompt using Nano Banana.

    Args:
        prompt: The positive image generation prompt (Col O or Col P).
        negative_prompt: The negative prompt (from shot data image_prompt_negative field).
        shot_id: Shot ID for logging / file naming.
        verbose: Print progress.

    Returns:
        A URL string pointing to the generated image.
        In mock mode, returns a placeholder URL.
        In real mode, uploads to Google Drive and returns the Drive URL.

    Raises:
        NanoBananaError: If generation fails after retries.
    """
    use_mock = os.environ.get("USE_MOCK_IMAGES", "true").lower() == "true"
    api_key = os.environ.get("NANO_BANANA_API_KEY", "")

    if use_mock or not api_key:
        return _mock_generate(shot_id, verbose)

    return _real_generate(prompt, negative_prompt, shot_id, verbose)


def _mock_generate(shot_id: str, verbose: bool) -> str:
    """Return a placeholder image URL without making any API call."""
    placeholder_id = uuid.uuid4().hex[:8]
    mock_url = f"https://mock-drive.example.com/images/{shot_id or placeholder_id}.png"
    if verbose:
        print(f"    [Nano Banana MOCK] {shot_id}: {mock_url}")
    return mock_url


def _real_generate(
    prompt: str,
    negative_prompt: str,
    shot_id: str,
    verbose: bool,
) -> str:
    """
    Call the real Nano Banana API.

    TODO: Implement when API documentation is received.
    The implementation should:
    1. POST to NANO_BANANA_BASE_URL/generate with prompt + negative_prompt
    2. Poll or await the result URL
    3. Download the image bytes
    4. Upload to Google Drive via drive_manager.upload_image()
    5. Return the Drive share URL
    """
    try:
        import requests
    except ImportError:
        raise NanoBananaError("requests is required. Run: pip install requests")

    api_key = os.environ["NANO_BANANA_API_KEY"]
    base_url = os.environ.get("NANO_BANANA_BASE_URL", "https://api.nanobana.ai/v1")
    max_retries = 3
    backoff = 2.0

    for attempt in range(max_retries):
        try:
            if verbose:
                print(f"    [Nano Banana] Generating image for {shot_id}...")

            # --- PLACEHOLDER: Replace with actual API call once docs are received ---
            response = requests.post(
                f"{base_url}/generate",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "prompt": prompt,
                    "negative_prompt": negative_prompt,
                    "shot_id": shot_id,
                },
                timeout=60,
            )
            response.raise_for_status()
            data = response.json()

            # Expected response structure (update once API docs received):
            image_url = data.get("image_url") or data.get("url") or data.get("output")
            if not image_url:
                raise NanoBananaError(f"No image URL in response: {data}")

            if verbose:
                print(f"    [Nano Banana] Generated: {image_url}")

            return image_url

        except Exception as e:
            if attempt < max_retries - 1:
                wait = backoff * (2 ** attempt)
                if verbose:
                    print(f"    [Nano Banana] Error ({e}), retrying in {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise NanoBananaError(
                    f"Image generation failed for {shot_id} after {max_retries} attempts: {e}"
                ) from e

    raise NanoBananaError(f"generate_image exhausted all retries for {shot_id}.")
