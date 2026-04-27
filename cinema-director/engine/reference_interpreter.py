#!/opt/homebrew/bin/python3
"""
Reference Interpreter — Agent 8.
Analyses reference images and videos (from the References tab of the pre-production sheet)
and produces structured context blocks for the Prompt Builder.
"""

import json
import os
import time
import base64
from dataclasses import dataclass, field
import anthropic

from integrations.preproduction_reader import ReferenceInfo
from knowledge_loader import load_knowledge

MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0

REFERENCE_INTERPRETER_IDENTITY = """
You are the Reference Interpreter Agent. You analyse visual reference material
(images and video frames) alongside a free-text description, and produce a structured
JSON context block for the Prompt Builder to apply to a specific range of shots.

Your output must be a valid JSON object with these fields:
{
  "shot_range": "string — the shot range this reference applies to",
  "colour_grade": "string — extracted colour grade description",
  "lighting": "string — extracted lighting description",
  "mood": "string — extracted mood/atmosphere",
  "props": "string — notable props/dressing visible",
  "style_notes": "string — lens character, grain, aspect ratio, camera style",
  "apply_to": ["list of fields that should be applied based on the free text description"]
}

apply_to valid values: "colour_grade", "lighting", "mood", "props", "style_notes"

If the free text description specifies which aspects to apply, honour it.
If unspecified, include all extracted fields in apply_to.

Return ONLY the JSON object. No markdown, no explanation.
"""


@dataclass
class ReferenceContext:
    shot_range: str
    colour_grade: str = ""
    lighting: str = ""
    mood: str = ""
    props: str = ""
    style_notes: str = ""
    apply_to: list[str] = field(default_factory=list)
    raw_description: str = ""


def interpret_references(
    references: list[ReferenceInfo],
    verbose: bool = False,
) -> dict[str, ReferenceContext]:
    """
    Interpret all references from the pre-production sheet.

    Args:
        references: List of ReferenceInfo objects from preproduction_reader.
        verbose: Print progress.

    Returns:
        Dict mapping shot_range string → ReferenceContext.
        Use PreProductionData.get_references_for_shot() to find the right entry.
    """
    if not references:
        return {}

    kb = load_knowledge("reference_interpreter")
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    result: dict[str, ReferenceContext] = {}

    for ref in references:
        if verbose:
            print(f"  [Reference Interpreter] Processing reference: shots {ref.shot_range}")

        ctx = _interpret_one(client, ref, kb, verbose)
        result[ref.shot_range] = ctx

    if verbose:
        print(f"  [Reference Interpreter] Processed {len(result)} references.")

    return result


def get_context_for_shot(
    shot_number: int,
    references: list[ReferenceInfo],
    reference_contexts: dict[str, ReferenceContext],
) -> ReferenceContext | None:
    """
    Find the most relevant ReferenceContext for a given shot number.
    Returns None if no reference covers this shot.
    """
    from integrations.preproduction_reader import _shot_in_range
    for ref in references:
        if _shot_in_range(ref.shot_range, shot_number):
            return reference_contexts.get(ref.shot_range)
    return None


def _interpret_one(
    client: anthropic.Anthropic,
    ref: ReferenceInfo,
    kb: str,
    verbose: bool,
) -> ReferenceContext:
    """Interpret a single reference entry."""

    # Build message content with images if available
    content: list[dict] = []

    # Attach images from Drive
    images_attached = 0
    for url in ref.media_urls:
        if _is_video_url(url):
            # For video: extract frames (if ffmpeg available), else skip
            frames = _extract_video_frames(url, verbose)
            for frame_bytes in frames:
                content.append(_image_block(frame_bytes))
                images_attached += 1
                if images_attached >= 8:  # Limit to 8 frames total
                    break
        else:
            img_bytes = _download_image_safe(url, verbose)
            if img_bytes:
                content.append(_image_block(img_bytes))
                images_attached += 1

    # Text task
    task_text = f"""Analyse this reference and produce a structured JSON context block.

SHOT RANGE: {ref.shot_range}
FREE TEXT DESCRIPTION: {ref.description}
NOTES: {ref.notes}

{"You have been provided with " + str(images_attached) + " reference image(s)/frame(s) above." if images_attached > 0 else "No reference images available — base your analysis on the free text description only."}

{f"KNOWLEDGE BASE:{chr(10)}{kb}" if kb else ""}

Return ONLY a valid JSON object with fields:
shot_range, colour_grade, lighting, mood, props, style_notes, apply_to
No markdown, no explanation."""

    content.append({"type": "text", "text": task_text})

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=1024,
                thinking={"type": "adaptive"},
                system=REFERENCE_INTERPRETER_IDENTITY,
                messages=[{"role": "user", "content": content}],
            )
            text_parts = [b.text for b in response.content if b.type == "text"]
            raw = "\n".join(text_parts).strip()

            # Strip markdown fences
            if raw.startswith("```"):
                lines = raw.split("\n")
                raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

            data = json.loads(raw)
            ctx = ReferenceContext(
                shot_range=str(data.get("shot_range", ref.shot_range)),
                colour_grade=str(data.get("colour_grade", "")),
                lighting=str(data.get("lighting", "")),
                mood=str(data.get("mood", "")),
                props=str(data.get("props", "")),
                style_notes=str(data.get("style_notes", "")),
                apply_to=list(data.get("apply_to", [])),
                raw_description=ref.description,
            )
            return ctx

        except json.JSONDecodeError as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(BASE_BACKOFF * (2 ** attempt))
            else:
                if verbose:
                    print(f"    WARNING: Could not parse reference JSON. Returning text-only context.")
                return _text_only_context(ref)

        except (anthropic.RateLimitError, anthropic.APIStatusError) as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(BASE_BACKOFF * (2 ** attempt))
            else:
                return _text_only_context(ref)

    return _text_only_context(ref)


def _text_only_context(ref: ReferenceInfo) -> ReferenceContext:
    """Fallback: return a context built only from the free text description."""
    return ReferenceContext(
        shot_range=ref.shot_range,
        mood=ref.description[:200] if ref.description else "",
        apply_to=["mood"],
        raw_description=ref.description,
    )


def _is_video_url(url: str) -> bool:
    """Check if a URL points to a video file."""
    video_extensions = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")
    return any(url.lower().endswith(ext) for ext in video_extensions)


def _download_image_safe(url: str, verbose: bool) -> bytes | None:
    """Download an image, returning None on failure."""
    try:
        from integrations.drive_manager import download_image
        return download_image(url, verbose=False)
    except Exception as e:
        if verbose:
            print(f"    [Reference Interpreter] Could not download image {url}: {e}")
        return None


def _extract_video_frames(url: str, verbose: bool) -> list[bytes]:
    """
    Extract key frames from a video URL using ffmpeg.
    Returns up to 8 frames as JPEG bytes.
    Falls back to empty list if ffmpeg is not available.
    """
    try:
        import tempfile
        import requests
        import ffmpeg as ff
    except ImportError:
        if verbose:
            print("    [Reference Interpreter] ffmpeg-python not available — skipping video frames.")
        return []

    try:
        # Download video to temp file
        response = requests.get(url, timeout=60)
        response.raise_for_status()

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            tmp.write(response.content)
            tmp_path = tmp.name

        # Extract 1 frame every 3 seconds, max 8 frames
        out, _ = (
            ff.input(tmp_path)
            .filter("fps", fps="1/3")
            .output("pipe:", format="image2pipe", vcodec="mjpeg", vframes=8)
            .run(capture_stdout=True, capture_stderr=True)
        )

        # Split JPEG bytes by JPEG SOI marker
        frames = _split_jpegs(out)
        if verbose:
            print(f"    [Reference Interpreter] Extracted {len(frames)} frames from video.")
        return frames[:8]

    except Exception as e:
        if verbose:
            print(f"    [Reference Interpreter] Video frame extraction failed: {e}")
        return []


def _split_jpegs(data: bytes) -> list[bytes]:
    """Split a concatenated JPEG stream into individual JPEG frames."""
    frames = []
    start = 0
    i = 0
    while i < len(data) - 1:
        if data[i] == 0xFF and data[i + 1] == 0xD8:  # JPEG SOI
            if start < i:
                frames.append(data[start:i])
            start = i
        i += 1
    if start < len(data):
        frames.append(data[start:])
    return [f for f in frames if f]


def _image_block(image_bytes: bytes) -> dict:
    """Build an Anthropic API image content block from raw bytes."""
    encoded = base64.standard_b64encode(image_bytes).decode("utf-8")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": encoded,
        },
    }
