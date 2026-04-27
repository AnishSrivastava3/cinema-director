#!/opt/homebrew/bin/python3
"""
Prompt Builder — Agent 7.
Builds one structured 7-part image generation prompt per SheetRow.
Sources character/costume details from the pre-production document.
Applies reference colour grade overrides where available.
"""

import os
import time
import anthropic

from engine.shot_mapper import SheetRow
from engine.reference_interpreter import ReferenceContext
from integrations.preproduction_reader import PreProductionData
from knowledge_loader import load_knowledge
from prompts.prompt_templates import PROMPT_BUILDER_IDENTITY, build_task

MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0


def build_prompts(
    rows: list[SheetRow],
    preproduction: PreProductionData,
    reference_contexts: dict[str, ReferenceContext],
    project_settings: dict,
    verbose: bool = False,
) -> list[SheetRow]:
    """
    Build AI base prompts (Col O) for all SheetRows that don't already have one,
    or rebuild them using updated shot parameters.

    Args:
        rows: SheetRow objects from the shot mapper.
        preproduction: Pre-production data (characters, locations, costumes).
        reference_contexts: Dict mapping shot_id → ReferenceContext (from reference_interpreter).
        project_settings: Project settings from Sheet 2.
        verbose: Print progress.

    Returns:
        The same rows list, with ai_base_prompt populated on each row.
    """
    kb = load_knowledge("prompt_builder")
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    for i, row in enumerate(rows):
        if verbose:
            print(f"  [Prompt Builder] Row {row.row_id} ({row.shot_id})...")

        preproduction_context = _build_preproduction_context(row, preproduction)
        ref_context_str = _format_reference_context(reference_contexts.get(row.shot_id))

        task = build_task(
            shot=row.shot_data,
            beat_text=row.beat_text,
            preproduction_context=preproduction_context,
            reference_context=ref_context_str,
            project_settings=project_settings,
        )

        system_with_kb = PROMPT_BUILDER_IDENTITY
        if kb:
            system_with_kb = f"{PROMPT_BUILDER_IDENTITY}\n\nKNOWLEDGE BASE:\n{kb}"

        prompt_text = _call_with_retry(client, system_with_kb, task, row.shot_id, verbose)
        row.ai_base_prompt = prompt_text

    if verbose:
        print(f"  [Prompt Builder] Built {len(rows)} prompts.")

    return rows


def rebuild_prompt_for_row(
    row: SheetRow,
    preproduction: PreProductionData,
    reference_contexts: dict[str, ReferenceContext],
    project_settings: dict,
    verbose: bool = False,
) -> str:
    """
    Rebuild the AI base prompt for a single row (used in regenerate mode).
    Returns the new prompt string.
    """
    kb = load_knowledge("prompt_builder")
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    preproduction_context = _build_preproduction_context(row, preproduction)
    ref_context_str = _format_reference_context(reference_contexts.get(row.shot_id))

    task = build_task(
        shot=row.shot_data,
        beat_text=row.beat_text,
        preproduction_context=preproduction_context,
        reference_context=ref_context_str,
        project_settings=project_settings,
    )

    system_with_kb = PROMPT_BUILDER_IDENTITY
    if kb:
        system_with_kb = f"{PROMPT_BUILDER_IDENTITY}\n\nKNOWLEDGE BASE:\n{kb}"

    return _call_with_retry(client, system_with_kb, task, row.shot_id, verbose)


def _build_preproduction_context(
    row: SheetRow, preproduction: PreProductionData
) -> str:
    """
    Extract relevant pre-production data for this row's characters and location.
    Returns a formatted string for injection into the prompt builder task.
    """
    parts: list[str] = []

    # Characters
    if row.characters_in_frame:
        char_names = [c.strip() for c in row.characters_in_frame.split(",")]
        for name in char_names:
            if not name:
                continue
            char = preproduction.get_character(name)
            if char:
                parts.append(f"CHARACTER: {char.name}")
                parts.append(f"  Appearance: {char.description}")
                if char.arc_notes:
                    parts.append(f"  Arc Notes: {char.arc_notes}")

                # Costume lookup — try to parse scene number from shot_id
                scene_num = _extract_scene_number(row.shot_id)
                if scene_num is not None:
                    costume = preproduction.get_costume(name, scene_num)
                    if costume:
                        parts.append(f"  Costume (Scene {scene_num}): {costume.description}")
                elif row.costume_notes:
                    parts.append(f"  Costume Notes: {row.costume_notes}")

    # Location
    if row.shot_data:
        location_name = row.shot_data.get("location_type", "")
        scene_heading = row.shot_data.get("scene_heading", "")
        loc = preproduction.get_location(location_name) or preproduction.get_location(scene_heading)
        if loc:
            parts.append(f"LOCATION: {loc.name} ({loc.int_ext})")
            parts.append(f"  Description: {loc.description}")
            if loc.notes:
                parts.append(f"  Notes: {loc.notes}")

    return "\n".join(parts) if parts else "No pre-production data available for this shot."


def _format_reference_context(ref: ReferenceContext | None) -> str:
    """Format a ReferenceContext into a string for injection."""
    if ref is None:
        return "No reference context for this shot."

    parts = [f"REFERENCE (applies to shots {ref.shot_range}):"]
    if ref.colour_grade and "colour_grade" in ref.apply_to:
        parts.append(f"  Colour Grade (OVERRIDE): {ref.colour_grade}")
    if ref.lighting and "lighting" in ref.apply_to:
        parts.append(f"  Lighting: {ref.lighting}")
    if ref.mood and "mood" in ref.apply_to:
        parts.append(f"  Mood: {ref.mood}")
    if ref.props and "props" in ref.apply_to:
        parts.append(f"  Props: {ref.props}")
    if ref.style_notes and "style_notes" in ref.apply_to:
        parts.append(f"  Style Notes: {ref.style_notes}")

    return "\n".join(parts)


def _extract_scene_number(shot_id: str) -> int | None:
    """Try to extract a scene number from a shot ID like 'S001'."""
    try:
        num = int(shot_id.replace("S", "").replace("s", "").strip())
        # Map shot number to approximate scene number (very rough)
        # A more precise mapping would use the shot_data dict
        return max(1, num // 5)
    except (ValueError, AttributeError):
        return None


def _call_with_retry(
    client: anthropic.Anthropic,
    system: str,
    task: str,
    shot_id: str,
    verbose: bool,
) -> str:
    """Call the Prompt Builder agent with retry logic."""
    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=2048,
                thinking={"type": "adaptive"},
                system=system,
                messages=[{"role": "user", "content": task}],
            )
            text_parts = [b.text for b in response.content if b.type == "text"]
            return "\n".join(text_parts).strip()

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"    Rate limit — waiting {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise RuntimeError(f"Rate limit for {shot_id}: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait = BASE_BACKOFF * (2 ** attempt)
                time.sleep(wait)
            else:
                raise RuntimeError(f"API error for {shot_id}: {e}") from e

    raise RuntimeError(f"prompt_builder exhausted retries for {shot_id}.")
