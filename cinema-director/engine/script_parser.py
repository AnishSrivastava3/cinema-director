#!/opt/homebrew/bin/python3
"""
Claude-powered script parser that extracts structured Scene objects from any plain text script.
Uses claude-opus-4-5 with extended thinking to deeply analyze narrative structure.
"""

import json
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Optional
import anthropic


MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0


@dataclass
class Scene:
    number: str
    heading: str
    location: str
    int_ext: str           # "INT" or "EXT"
    time_of_day: str
    characters: list[str]
    action_lines: str
    dialogue: list[dict]   # [{"character": "NAME", "line": "text"}]
    emotional_value: str   # extracted by Claude
    act_position: str      # "Act 1 Setup", "Act 2 Confrontation", etc.
    subtext: str           # key subtext extracted by Claude


PARSER_SYSTEM_PROMPT = """
You are an expert script analyst with deep knowledge of US dramatic structure, scene analysis,
and narrative architecture. Your task is to parse a screenplay or script excerpt and return
a structured JSON array of scene objects.

For each scene you must extract:
- number: scene number as a string (e.g., "1", "2", "3")
- heading: the scene heading (e.g., "INT. APARTMENT - NIGHT")
- location: the specific location name (e.g., "APARTMENT", "BROOKLYN BRIDGE")
- int_ext: "INT" for interior, "EXT" for exterior, "INT/EXT" for transitions
- time_of_day: e.g., "NIGHT", "DAY", "DAWN", "DUSK", "CONTINUOUS", "MORNING"
- characters: array of character names who appear or speak in the scene
- action_lines: the full action/description text of the scene (preserve original language)
- dialogue: array of {"character": "NAME", "line": "text"} objects in order of appearance
- emotional_value: your analysis of the dominant emotional register and polarity shift in the scene
  (e.g., "Hope collapses into grief — Maya's eleven-year mission revealed as meaningless")
- act_position: structural position in the narrative (e.g., "Act 1 Setup",
  "Act 1 Inciting Incident", "Act 2 Rising Action", "Act 2 Midpoint", "Act 2 All Is Lost",
  "Act 3 Climax", "Act 3 Resolution")
- subtext: the key subtext of the scene — what is NOT being said, what objects carry meaning,
  what the characters want vs. what they say

Return ONLY a valid JSON array. No markdown fences, no explanation, no preamble.
The output must be directly parseable by json.loads().

Example structure:
[
  {
    "number": "1",
    "heading": "INT. FEDERAL SAFE HOUSE - KITCHEN - 3:47 AM",
    "location": "FEDERAL SAFE HOUSE - KITCHEN",
    "int_ext": "INT",
    "time_of_day": "NIGHT",
    "characters": ["MAYA CHEN"],
    "action_lines": "A spartan apartment...",
    "dialogue": [{"character": "MAYA", "line": "Eleven years."}],
    "emotional_value": "Grief compressed — professional identity destroyed",
    "act_position": "Act 1 Inciting Incident",
    "subtext": "The letter is not about the mission ending — it is about whether Maya exists without it"
  }
]
"""


def parse_script(script_text: str, verbose: bool = False) -> list[Scene]:
    """
    Parse a plain text script into a list of Scene objects using Claude.

    Args:
        script_text: The raw text of the script.
        verbose: If True, print progress messages.

    Returns:
        List of Scene dataclass instances.
    """
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    task = f"""Parse the following script into structured scene objects.
Return ONLY a valid JSON array with no markdown fences or explanation.

SCRIPT:
{script_text}
"""

    if verbose:
        print("  [Script Parser] Sending script to Claude for structural analysis...")

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=8000,
                thinking={"type": "adaptive"},
                system=PARSER_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": task}],
            )

            # Extract text blocks only
            text_parts = []
            for block in response.content:
                if block.type == "text":
                    text_parts.append(block.text)
            raw_json = "\n".join(text_parts).strip()

            # Strip any accidental markdown fences
            if raw_json.startswith("```"):
                lines = raw_json.split("\n")
                raw_json = "\n".join(lines[1:-1]) if lines[-1].strip() == "```" else "\n".join(lines[1:])

            scenes_data = json.loads(raw_json)

            scenes = []
            for i, sd in enumerate(scenes_data):
                scene = Scene(
                    number=str(sd.get("number", str(i + 1))),
                    heading=sd.get("heading", ""),
                    location=sd.get("location", ""),
                    int_ext=sd.get("int_ext", "INT"),
                    time_of_day=sd.get("time_of_day", ""),
                    characters=sd.get("characters", []),
                    action_lines=sd.get("action_lines", ""),
                    dialogue=sd.get("dialogue", []),
                    emotional_value=sd.get("emotional_value", ""),
                    act_position=sd.get("act_position", ""),
                    subtext=sd.get("subtext", ""),
                )
                scenes.append(scene)

            if verbose:
                print(f"  [Script Parser] Successfully parsed {len(scenes)} scene(s).")

            return scenes

        except json.JSONDecodeError as e:
            if attempt < MAX_RETRIES - 1:
                if verbose:
                    print(f"  [Script Parser] JSON parse error, retrying ({attempt + 2}/{MAX_RETRIES})...")
                time.sleep(BASE_BACKOFF * (2 ** attempt))
            else:
                raise RuntimeError(f"Script parser could not produce valid JSON after {MAX_RETRIES} attempts: {e}")

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Script Parser] Rate limit — waiting {wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"Rate limit exceeded: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Script Parser] API error {e.status_code} — waiting {wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"API error: {e}") from e

    raise RuntimeError("parse_script exhausted all retries.")


def scenes_to_context_string(scenes: list[Scene]) -> str:
    """
    Convert a list of Scene objects into a rich context string for agent prompts.
    """
    parts = []
    for scene in scenes:
        dialogue_text = ""
        if scene.dialogue:
            dialogue_lines = [f"    {d['character']}: \"{d['line']}\"" for d in scene.dialogue]
            dialogue_text = "\n  DIALOGUE:\n" + "\n".join(dialogue_lines)

        characters_str = ", ".join(scene.characters) if scene.characters else "No named characters"

        part = f"""SCENE {scene.number}: {scene.heading}
  INT/EXT: {scene.int_ext} | TIME: {scene.time_of_day}
  LOCATION: {scene.location}
  CHARACTERS: {characters_str}
  ACT POSITION: {scene.act_position}
  EMOTIONAL VALUE: {scene.emotional_value}
  SUBTEXT: {scene.subtext}
  ACTION:
  {scene.action_lines[:800]}{'...' if len(scene.action_lines) > 800 else ''}{dialogue_text}"""
        parts.append(part)

    return "\n\n" + "=" * 60 + "\n\n".join(parts) + "\n\n" + "=" * 60
