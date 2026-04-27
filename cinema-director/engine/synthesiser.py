#!/opt/homebrew/bin/python3
"""
Synthesis engine: the neutral Chair agent that produces the final shot list
from all debate rounds. Outputs both shot_division.json and shot_division.md.
"""

import json
import os
import time
from pathlib import Path
from typing import Optional
import anthropic

from prompts.knowledge_bases import CHAIR_PROMPT
from engine.script_parser import Scene

MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0

# The exact JSON schema fields required for each shot
SHOT_SCHEMA_DESCRIPTION = """
Each shot object MUST have ALL of these exact fields:
{
  "shot_id": "S001",
  "scene_number": "1",
  "scene_heading": "INT. APARTMENT - NIGHT",
  "shot_type": "CLOSE-UP",
  "shot_coverage_type": "reaction",
  "framing": "Face fills 70% of frame, eyes in upper third",
  "lens_equivalent_mm": 85,
  "depth_of_field": "Extremely shallow — subject sharp, background soft bokeh",
  "camera_angle": "Eye-level",
  "lighting_mood": "High contrast, single practical, warm 2700K",
  "lighting_ratio": "4:1 key to fill",
  "colour_palette": "Warm amber foreground, cool blue background",
  "colour_grade_style": "Teal-and-orange grade, high contrast",
  "location_type": "Interior — Manhattan apartment",
  "time_of_day": "Night",
  "characters_in_frame": ["MAYA — late 30s, exhausted"],
  "wardrobe_in_frame": "Grey oversized sweater",
  "action_frozen_moment": "Maya's eyes register the letter's final line — jaw slightly dropped",
  "emotional_intent": "Isolation, realisation, grief",
  "key_props_visible": ["crumpled letter", "dim table lamp"],
  "background_detail": "Blurred city lights through rain-streaked window",
  "visual_reference_film": "Blade Runner 2049 — lonely interiors",
  "director_note": "Time has stopped — total stillness despite internal devastation",
  "sequence_note": "Shot 3 of 5 — bridges wide establishing and extreme close-up",
  "production_design_note": "Cluttered desk signals chronic overwhelm",
  "editor_coverage_note": "Essential — emotional anchor; without this, cut from wide to ECU is too abrupt",
  "agent_consensus_summary": "All 6 agreed on CU. DoP pushed for single-source; Director insisted eyes in upper-third.",
  "camera_movement": "static",
  "image_prompt_negative": "motion blur, multiple people, daylight, cheerful, bright colors",
  "nano_banana_image_prompt": "Cinematic close-up portrait of a tired woman in grey sweater reading a devastating letter, single warm amber table lamp, deep shadows, shallow depth of field, city bokeh background, teal-and-orange Hollywood grade, photorealistic, 8K, film grain, anamorphic"
}

shot_coverage_type MUST be one of: establishing, aerial, master, coverage, insert, reaction, POV, cutaway
lens_equivalent_mm MUST be an integer (e.g., 35, 50, 85, 135)
characters_in_frame and key_props_visible MUST be arrays (even if empty)
"""

SYNTHESIS_TASK = """
You are the neutral Chair. You have received the complete debate transcript from all rounds
and all six expert agents.

Your task: produce the definitive shot division list for this script as a JSON array.

CRITICAL OUTPUT REQUIREMENTS:
1. Return ONLY a valid JSON array — no markdown code fences, no explanation text, no preamble.
2. Every shot object must contain ALL required fields listed in the schema.
3. Shot IDs must be sequential: S001, S002, S003, etc.
4. Cover every scene. Do not skip any scene.
5. Each scene should have a minimum of 3–8 shots depending on its complexity.
6. shot_coverage_type must be exactly one of: establishing, aerial, master, coverage, insert, reaction, POV, cutaway
7. lens_equivalent_mm must be an integer.
8. The nano_banana_image_prompt must be rich and specific — minimum 40 words per shot.
9. agent_consensus_summary must cite which agents agreed, which challenged, and how the Chair adjudicated.

The output MUST start with [ and end with ] with no other characters before or after.
"""


def _clean_json_response(raw: str) -> str:
    """Strip any accidental markdown fences or surrounding text from a JSON response."""
    raw = raw.strip()

    # Remove markdown code fences
    if raw.startswith("```json"):
        raw = raw[7:]
    elif raw.startswith("```"):
        raw = raw[3:]

    if raw.endswith("```"):
        raw = raw[:-3]

    raw = raw.strip()

    # Find the first [ and last ] to extract just the JSON array
    start = raw.find("[")
    end = raw.rfind("]")
    if start != -1 and end != -1 and end > start:
        raw = raw[start:end + 1]

    return raw.strip()


def synthesise(
    scenes: list[Scene],
    debate_context: str,
    output_dir: str,
    verbose: bool = False,
) -> tuple[list[dict], Path, Path]:
    """
    Run the synthesis Chair agent to produce the final shot list.

    Args:
        scenes: Parsed Scene objects.
        debate_context: Formatted string of all debate rounds.
        output_dir: Directory to save output files.
        verbose: Print progress to stdout.

    Returns:
        Tuple of (shot_list, json_path, md_path)
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    full_task = f"""{SYNTHESIS_TASK}

REQUIRED SHOT SCHEMA (every field required):
{SHOT_SCHEMA_DESCRIPTION}

FULL DEBATE TRANSCRIPT:
{debate_context}"""

    if verbose:
        print("\n[Synthesiser] Sending full debate to Chair for final shot list synthesis...")
        print(f"  Context length: {len(full_task):,} characters")

    shot_list = None

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=8000,
                thinking={"type": "adaptive"},
                system=CHAIR_PROMPT,
                messages=[{"role": "user", "content": full_task}],
            )

            # Extract text blocks
            text_parts = []
            for block in response.content:
                if block.type == "text":
                    text_parts.append(block.text)
            raw_output = "\n".join(text_parts)

            if verbose:
                print(f"  [Synthesiser] Received {len(raw_output):,} chars from Chair.")

            cleaned = _clean_json_response(raw_output)
            shot_list = json.loads(cleaned)

            if not isinstance(shot_list, list):
                raise ValueError("Synthesiser output is not a JSON array.")

            if verbose:
                print(f"  [Synthesiser] Successfully parsed {len(shot_list)} shots.")

            break

        except json.JSONDecodeError as e:
            if attempt < MAX_RETRIES - 1:
                if verbose:
                    print(f"  [Synthesiser] JSON parse error ({e}), retrying ({attempt + 2}/{MAX_RETRIES})...")
                time.sleep(BASE_BACKOFF * (2 ** attempt))
                # On retry, add stronger instruction
                full_task = full_task + "\n\nCRITICAL: Previous attempt produced invalid JSON. Return ONLY the raw JSON array starting with [ and ending with ]."
            else:
                # Last resort: try to recover partial JSON
                if verbose:
                    print(f"  [Synthesiser] WARNING: Could not parse JSON after {MAX_RETRIES} attempts. Attempting recovery...")
                shot_list = _attempt_json_recovery(raw_output, verbose)
                if shot_list is None:
                    raise RuntimeError(f"Synthesiser failed to produce valid JSON: {e}")

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Synthesiser] Rate limit — waiting {wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"Rate limit exceeded: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Synthesiser] API error {e.status_code} — waiting {wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"API error: {e}") from e

    if shot_list is None:
        raise RuntimeError("Synthesiser returned no usable output.")

    # Validate and fill any missing required fields with defaults
    shot_list = _validate_and_normalize_shots(shot_list, verbose)

    # Save outputs
    json_path = output_path / "shot_division.json"
    md_path = output_path / "shot_division.md"

    _save_json(shot_list, json_path)
    _save_markdown(shot_list, scenes, md_path)

    if verbose:
        print(f"  [Synthesiser] Saved JSON: {json_path}")
        print(f"  [Synthesiser] Saved Markdown: {md_path}")

    return shot_list, json_path, md_path


def _attempt_json_recovery(raw: str, verbose: bool = False) -> Optional[list]:
    """
    Attempt to recover a partial JSON array from a malformed response.
    """
    try:
        # Try finding any valid JSON array in the text
        start = raw.find("[")
        if start == -1:
            return None

        # Walk backwards from end to find last complete object
        depth = 0
        in_string = False
        best_end = -1
        for i, ch in enumerate(raw[start:], start):
            if ch == '"' and (i == 0 or raw[i - 1] != '\\'):
                in_string = not in_string
            if not in_string:
                if ch == '[' or ch == '{':
                    depth += 1
                elif ch == ']' or ch == '}':
                    depth -= 1
                    if depth == 0 and ch == ']':
                        best_end = i
                        break

        if best_end == -1:
            return None

        candidate = raw[start:best_end + 1]
        result = json.loads(candidate)
        if isinstance(result, list) and len(result) > 0:
            if verbose:
                print(f"  [Synthesiser] Recovery successful: {len(result)} shots recovered.")
            return result
    except Exception:
        pass

    return None


REQUIRED_SHOT_FIELDS = {
    "shot_id": "S???",
    "scene_number": "?",
    "scene_heading": "UNKNOWN",
    "shot_type": "MEDIUM SHOT",
    "shot_coverage_type": "coverage",
    "framing": "Standard framing",
    "lens_equivalent_mm": 50,
    "depth_of_field": "Moderate depth of field",
    "camera_angle": "Eye-level",
    "lighting_mood": "Naturalistic",
    "lighting_ratio": "2:1 key to fill",
    "colour_palette": "Neutral",
    "colour_grade_style": "Naturalistic grade",
    "location_type": "Interior",
    "time_of_day": "Day",
    "characters_in_frame": [],
    "wardrobe_in_frame": "As scripted",
    "action_frozen_moment": "Character in action",
    "emotional_intent": "Dramatic",
    "key_props_visible": [],
    "background_detail": "Environment as scripted",
    "visual_reference_film": "N/A",
    "director_note": "N/A",
    "sequence_note": "N/A",
    "production_design_note": "N/A",
    "editor_coverage_note": "Standard coverage",
    "agent_consensus_summary": "Agent consensus not captured",
    "image_prompt_negative": "motion blur, overexposed, underexposed",
    "nano_banana_image_prompt": "Cinematic shot, professional photography, film grain",
}

VALID_COVERAGE_TYPES = {
    "establishing", "aerial", "master", "coverage",
    "insert", "reaction", "POV", "cutaway"
}


def _validate_and_normalize_shots(shot_list: list[dict], verbose: bool = False) -> list[dict]:
    """
    Ensure all shots have required fields and valid values.
    """
    normalized = []
    for i, shot in enumerate(shot_list):
        shot_id = f"S{(i + 1):03d}"

        # Ensure shot_id is sequential
        if not shot.get("shot_id"):
            shot["shot_id"] = shot_id

        # Fill missing required fields with defaults
        for field, default in REQUIRED_SHOT_FIELDS.items():
            if field not in shot or shot[field] is None:
                shot[field] = default
                if verbose:
                    print(f"  [Synthesiser] Shot {shot['shot_id']}: filled missing field '{field}' with default.")

        # Validate shot_coverage_type
        if shot.get("shot_coverage_type") not in VALID_COVERAGE_TYPES:
            original = shot.get("shot_coverage_type", "")
            shot["shot_coverage_type"] = "coverage"
            if verbose:
                print(f"  [Synthesiser] Shot {shot['shot_id']}: invalid coverage_type '{original}' → 'coverage'")

        # Ensure lens_equivalent_mm is integer
        try:
            shot["lens_equivalent_mm"] = int(shot["lens_equivalent_mm"])
        except (TypeError, ValueError):
            shot["lens_equivalent_mm"] = 50

        # Ensure array fields are arrays
        for array_field in ("characters_in_frame", "key_props_visible"):
            if not isinstance(shot.get(array_field), list):
                val = shot.get(array_field, "")
                if isinstance(val, str) and val:
                    shot[array_field] = [val]
                else:
                    shot[array_field] = []

        normalized.append(shot)

    return normalized


def _save_json(shot_list: list[dict], path: Path) -> None:
    """Save the shot list as a formatted JSON array."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(shot_list, f, indent=2, ensure_ascii=False)


def _save_markdown(shot_list: list[dict], scenes: list[Scene], path: Path) -> None:
    """Save the shot list as a human-readable Markdown document."""
    lines = [
        "# Shot Division — Final Production Shot List",
        "",
        f"**Total Shots:** {len(shot_list)}  ",
        f"**Total Scenes:** {len(scenes)}  ",
        "",
        "---",
        "",
    ]

    # Group shots by scene
    shots_by_scene: dict[str, list[dict]] = {}
    for shot in shot_list:
        scene_num = str(shot.get("scene_number", "?"))
        if scene_num not in shots_by_scene:
            shots_by_scene[scene_num] = []
        shots_by_scene[scene_num].append(shot)

    for scene in scenes:
        scene_shots = shots_by_scene.get(scene.number, [])
        lines.append(f"## Scene {scene.number}: {scene.heading}")
        lines.append("")
        lines.append(f"**Act Position:** {scene.act_position}  ")
        lines.append(f"**Emotional Value:** {scene.emotional_value}  ")
        lines.append(f"**Subtext:** {scene.subtext}  ")
        lines.append(f"**Shots in Scene:** {len(scene_shots)}  ")
        lines.append("")

        if not scene_shots:
            lines.append("_No shots assigned to this scene._")
            lines.append("")
            continue

        for shot in scene_shots:
            lines.append(f"### {shot['shot_id']} — {shot['shot_type']}")
            lines.append("")
            lines.append(f"| Field | Value |")
            lines.append(f"|-------|-------|")

            field_display = [
                ("Coverage Type", shot.get("shot_coverage_type", "")),
                ("Framing", shot.get("framing", "")),
                ("Lens (mm equiv.)", str(shot.get("lens_equivalent_mm", ""))),
                ("Depth of Field", shot.get("depth_of_field", "")),
                ("Camera Angle", shot.get("camera_angle", "")),
                ("Lighting Mood", shot.get("lighting_mood", "")),
                ("Lighting Ratio", shot.get("lighting_ratio", "")),
                ("Colour Palette", shot.get("colour_palette", "")),
                ("Colour Grade", shot.get("colour_grade_style", "")),
                ("Location Type", shot.get("location_type", "")),
                ("Time of Day", shot.get("time_of_day", "")),
                ("Characters in Frame", ", ".join(shot.get("characters_in_frame", [])) or "—"),
                ("Wardrobe", shot.get("wardrobe_in_frame", "")),
                ("Frozen Moment", shot.get("action_frozen_moment", "")),
                ("Emotional Intent", shot.get("emotional_intent", "")),
                ("Key Props", ", ".join(shot.get("key_props_visible", [])) or "—"),
                ("Background", shot.get("background_detail", "")),
                ("Visual Reference", shot.get("visual_reference_film", "")),
            ]

            for label, value in field_display:
                safe_value = str(value).replace("|", "\\|")
                lines.append(f"| **{label}** | {safe_value} |")

            lines.append("")
            lines.append(f"**Director Note:** {shot.get('director_note', '')}  ")
            lines.append(f"**Sequence Note:** {shot.get('sequence_note', '')}  ")
            lines.append(f"**Production Design Note:** {shot.get('production_design_note', '')}  ")
            lines.append(f"**Editor Coverage Note:** {shot.get('editor_coverage_note', '')}  ")
            lines.append("")
            lines.append(f"**Agent Consensus:** _{shot.get('agent_consensus_summary', '')}_  ")
            lines.append("")
            lines.append(f"**Image Prompt (Nano Banana):**")
            lines.append(f"> {shot.get('nano_banana_image_prompt', '')}  ")
            lines.append("")
            lines.append(f"**Negative Prompt:** `{shot.get('image_prompt_negative', '')}`  ")
            lines.append("")
            lines.append("---")
            lines.append("")

    lines.append("_Generated by Cinema Director Multi-Agent System_")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
