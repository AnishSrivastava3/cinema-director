#!/opt/homebrew/bin/python3
"""
Script Timer: breaks each parsed scene into ~2-second visual beats.
Each beat represents one row in the final Google Sheet.
Uses Claude to identify the natural 2-second moments in each scene.
"""

import json
import os
import time
from dataclasses import dataclass, field
import anthropic

from engine.script_parser import Scene

MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0

TIMER_SYSTEM_PROMPT = """
You are a script timing specialist. Your task is to break a screenplay scene into
approximately 2-second visual beats — the individual moments that a camera would capture
as distinct images.

A beat is a single visual unit: one action, one reaction, one held moment, one reveal.
A beat is NOT a paragraph or a full exchange of dialogue — it is the smallest unit of
meaning that justifies its own image.

Guidelines:
- Dialogue lines: each SHORT line (under 10 words) = 1 beat. Longer speeches = 2-3 beats.
- Action: continuous action = 1 beat per distinct movement or position change.
- Reaction: a character's reaction to something = 1 beat.
- Transition moments (standing up, walking across room, picking up object) = 1 beat each.
- Pure description (establishing atmosphere) = 1-2 beats.

For each beat, identify:
- beat_index: sequential integer starting at 0
- beat_text: a short description of what happens in this beat (1-2 sentences max)
- beat_type: one of "dialogue", "action", "reaction", "transition", "atmosphere"
- approx_duration_sec: target duration in seconds (1.5, 2.0, 2.5, or 3.0)

Return ONLY a valid JSON array of beat objects. No markdown, no explanation.
"""


@dataclass
class Beat:
    scene_number: str
    beat_index: int
    beat_text: str
    beat_type: str
    approx_duration_sec: float


def time_scenes(scenes: list[Scene], verbose: bool = False) -> list[Beat]:
    """
    Break all scenes into 2-second beats.

    Args:
        scenes: List of parsed Scene objects.
        verbose: Print progress to stdout.

    Returns:
        Flat list of Beat objects across all scenes.
    """
    all_beats: list[Beat] = []
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    for scene in scenes:
        if verbose:
            print(f"  [Script Timer] Timing Scene {scene.number}: {scene.heading}")

        scene_beats = _time_one_scene(client, scene, verbose)
        all_beats.extend(scene_beats)

    if verbose:
        print(f"  [Script Timer] Total beats: {len(all_beats)} across {len(scenes)} scenes.")

    return all_beats


def _time_one_scene(
    client: anthropic.Anthropic, scene: Scene, verbose: bool
) -> list[Beat]:
    """Break a single scene into beats."""

    dialogue_text = ""
    if scene.dialogue:
        lines = [f'{d["character"]}: "{d["line"]}"' for d in scene.dialogue]
        dialogue_text = "\nDIALOGUE:\n" + "\n".join(lines)

    task = f"""Break this scene into approximately 2-second visual beats.

SCENE {scene.number}: {scene.heading}
INT/EXT: {scene.int_ext} | TIME: {scene.time_of_day}
EMOTIONAL VALUE: {scene.emotional_value}

ACTION:
{scene.action_lines}{dialogue_text}

Return a JSON array of beat objects. Each beat must have:
- beat_index (integer, starting at 0)
- beat_text (1-2 sentences describing the visual moment)
- beat_type ("dialogue" | "action" | "reaction" | "transition" | "atmosphere")
- approx_duration_sec (1.5, 2.0, 2.5, or 3.0)

Return ONLY the JSON array, no explanation."""

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=4096,
                thinking={"type": "adaptive"},
                system=TIMER_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": task}],
            )

            text_parts = [
                block.text for block in response.content if block.type == "text"
            ]
            raw = "\n".join(text_parts).strip()

            # Strip markdown fences
            if raw.startswith("```"):
                lines = raw.split("\n")
                raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

            beats_data = json.loads(raw)

            beats = []
            for bd in beats_data:
                beat = Beat(
                    scene_number=scene.number,
                    beat_index=int(bd.get("beat_index", 0)),
                    beat_text=str(bd.get("beat_text", "")),
                    beat_type=str(bd.get("beat_type", "action")),
                    approx_duration_sec=float(bd.get("approx_duration_sec", 2.0)),
                )
                beats.append(beat)

            if verbose:
                print(
                    f"    Scene {scene.number}: {len(beats)} beats "
                    f"({sum(b.approx_duration_sec for b in beats):.1f}s)"
                )
            return beats

        except json.JSONDecodeError as e:
            if attempt < MAX_RETRIES - 1:
                if verbose:
                    print(f"    JSON parse error, retrying ({attempt + 2}/{MAX_RETRIES})...")
                time.sleep(BASE_BACKOFF * (2 ** attempt))
            else:
                # Fallback: generate one beat per line of action
                if verbose:
                    print(f"    WARNING: Could not parse beats for scene {scene.number}. Using fallback.")
                return _fallback_beats(scene)

        except (anthropic.RateLimitError, anthropic.APIStatusError) as e:
            status = getattr(e, "status_code", 429)
            if attempt < MAX_RETRIES - 1:
                wait = BASE_BACKOFF * (2 ** attempt)
                time.sleep(wait)
            else:
                if verbose:
                    print(f"    API error for scene {scene.number}. Using fallback.")
                return _fallback_beats(scene)

    return _fallback_beats(scene)


def _fallback_beats(scene: Scene) -> list[Beat]:
    """
    Generate simple beats without a Claude call.
    Used as a fallback if the API call fails.
    One beat per 30 words of action text, plus one per dialogue line.
    """
    beats: list[Beat] = []
    idx = 0

    # Split action lines into roughly 30-word chunks
    words = scene.action_lines.split()
    chunk_size = 30
    for i in range(0, max(len(words), 1), chunk_size):
        chunk = " ".join(words[i : i + chunk_size])
        beats.append(Beat(
            scene_number=scene.number,
            beat_index=idx,
            beat_text=chunk[:200],
            beat_type="action",
            approx_duration_sec=2.0,
        ))
        idx += 1

    # One beat per dialogue line
    for d in scene.dialogue:
        beats.append(Beat(
            scene_number=scene.number,
            beat_index=idx,
            beat_text=f'{d["character"]}: "{d["line"]}"',
            beat_type="dialogue",
            approx_duration_sec=2.0,
        ))
        idx += 1

    return beats if beats else [Beat(
        scene_number=scene.number,
        beat_index=0,
        beat_text=f"Scene {scene.number}: {scene.heading}",
        beat_type="atmosphere",
        approx_duration_sec=2.0,
    )]
