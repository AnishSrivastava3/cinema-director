#!/opt/homebrew/bin/python3
"""
Pipeline orchestrator: wires all components together for each of the 5 run modes.

Run modes:
  full       — script → screenplay → parse → pre-prod → debate → synthesise →
                time → map → interpret refs → build prompts → write sheet
  debate     — debate + synthesis only (no sheet, no images)
  update     — rebuild prompts from existing shot list + current pre-prod data
  regenerate — detect changed rows → rebuild prompts → regenerate images
  generate   — generate images for approved rows with empty Col Q only
"""

import asyncio
import os
import time
from pathlib import Path

from engine.text_extractor import extract_text
from engine.screenplay_converter import convert_to_screenplay
from engine.script_parser import parse_script, Scene
from engine.debate import run_debate, format_debate_for_synthesis
from engine.synthesiser import synthesise
from engine.script_timer import time_scenes
from engine.shot_mapper import map_shots_to_beats, SheetRow
from engine.reference_interpreter import interpret_references
from engine.prompt_builder import build_prompts, rebuild_prompt_for_row
from engine.change_detector import (
    save_hashes, load_hashes, find_dirty_rows, rows_from_sheet_records
)
from integrations.preproduction_reader import load_preproduction, PreProductionData
from integrations.sheet_manager import (
    write_rows, read_rows, update_image_columns,
    read_approved_rows, write_debate_log, get_project_settings,
)
from integrations.nano_banana import generate_image


# ---------------------------------------------------------------------------
# Public pipeline entry points
# ---------------------------------------------------------------------------

async def run_full(
    script_path: str,
    preproduction_sheet_id: str,
    shot_division_sheet_id: str,
    output_dir: str = "output/",
    rounds: int = 3,
    verbose: bool = False,
) -> list[SheetRow]:
    """
    Full pipeline: text extraction → screenplay conversion → parse →
    pre-prod read → debate → synthesise → time → map → refs → prompts → write sheet.
    Does NOT generate images — waits for human approval first.
    """
    t_start = time.time()
    run_id = Path(script_path).stem

    # Step 1: Extract text
    _log(verbose, "[1/10] Extracting script text...")
    raw_text = extract_text(script_path)
    _log(verbose, f"  Extracted {len(raw_text):,} chars from {script_path}")

    # Step 2: Convert to screenplay
    _log(verbose, "[2/10] Converting to screenplay format (Agent 0)...")
    t0 = time.time()
    screenplay_text = convert_to_screenplay(raw_text, verbose=verbose)
    _log(verbose, f"  Screenplay conversion: {time.time() - t0:.1f}s")

    # Step 3: Parse screenplay
    _log(verbose, "[3/10] Parsing screenplay (Script Parser)...")
    t0 = time.time()
    scenes = parse_script(screenplay_text, verbose=verbose)
    _log(verbose, f"  Parsed {len(scenes)} scene(s) in {time.time() - t0:.1f}s")

    # Step 4: Load pre-production data
    _log(verbose, "[4/10] Loading pre-production data...")
    preproduction = load_preproduction(preproduction_sheet_id, verbose=verbose)

    # Step 5: Debate (3 rounds, 6 agents in parallel)
    _log(verbose, f"[5/10] Running {rounds}-round multi-agent debate...")
    t0 = time.time()
    all_rounds = await run_debate(scenes, num_rounds=rounds, verbose=verbose)
    _log(verbose, f"  Debate: {len(all_rounds)} round(s) in {time.time() - t0:.1f}s")

    # Step 6: Synthesise
    _log(verbose, "[6/10] Synthesising final shot list (Chair)...")
    t0 = time.time()
    debate_context = format_debate_for_synthesis(scenes, all_rounds)
    shot_list, json_path, md_path = synthesise(
        scenes=scenes,
        debate_context=debate_context,
        output_dir=output_dir,
        verbose=verbose,
    )
    _log(verbose, f"  Synthesis: {len(shot_list)} shots in {time.time() - t0:.1f}s")

    # Step 7: Time scenes into 2-second beats
    _log(verbose, "[7/10] Timing scenes into 2-second beats...")
    t0 = time.time()
    beats = time_scenes(scenes, verbose=verbose)
    _log(verbose, f"  Timed: {len(beats)} beats in {time.time() - t0:.1f}s")

    # Step 8: Map shots to beats → SheetRows
    _log(verbose, "[8/10] Mapping shots to beats...")
    rows = map_shots_to_beats(beats, shot_list, verbose=verbose)

    # Step 9: Interpret references
    _log(verbose, "[9/10] Interpreting reference material...")
    reference_contexts = interpret_references(preproduction.references, verbose=verbose)

    # Step 10: Build prompts (Agent 7)
    _log(verbose, "[10/10] Building image prompts (Agent 7)...")
    t0 = time.time()
    project_settings = get_project_settings(shot_division_sheet_id, verbose=verbose)
    rows = build_prompts(rows, preproduction, reference_contexts, project_settings, verbose=verbose)
    _log(verbose, f"  Prompts built in {time.time() - t0:.1f}s")

    # Write to sheet (Cols A–O, S checkboxes start unchecked)
    _log(verbose, "Writing to Google Sheet...")
    write_rows(shot_division_sheet_id, rows, verbose=verbose)

    # Save debate log
    write_debate_log(shot_division_sheet_id, debate_context, verbose=verbose)

    # Save row hashes for change detection
    save_hashes(rows, run_id)

    total = time.time() - t_start
    _log(verbose, f"\nFull pipeline complete: {len(rows)} rows in {total:.1f}s")
    _log(verbose, f"Shot list JSON: {json_path}")
    _log(verbose, f"Shot list MD:   {md_path}")
    _log(verbose, "Awaiting human approval (Col S) before image generation.")

    return rows


async def run_debate_only(
    script_path: str,
    output_dir: str = "output/",
    rounds: int = 3,
    verbose: bool = False,
) -> tuple[list[dict], list[Scene]]:
    """
    Debate + synthesis only. No sheet. No images. Returns (shot_list, scenes).
    """
    raw_text = extract_text(script_path)
    screenplay_text = convert_to_screenplay(raw_text, verbose=verbose)
    scenes = parse_script(screenplay_text, verbose=verbose)

    _log(verbose, f"Running {rounds}-round debate ({len(scenes)} scenes)...")
    all_rounds = await run_debate(scenes, num_rounds=rounds, verbose=verbose)

    debate_context = format_debate_for_synthesis(scenes, all_rounds)
    shot_list, json_path, md_path = synthesise(
        scenes=scenes,
        debate_context=debate_context,
        output_dir=output_dir,
        verbose=verbose,
    )

    _log(verbose, f"Debate complete: {len(shot_list)} shots → {json_path}")
    return shot_list, scenes


def run_update(
    script_path: str,
    preproduction_sheet_id: str,
    shot_division_sheet_id: str,
    output_dir: str = "output/",
    verbose: bool = False,
) -> list[SheetRow]:
    """
    Re-run from prompt building onward using the existing shot list JSON.
    Use this after editing the pre-production sheet without re-running the debate.
    """
    # Load existing shot list
    shot_list_path = Path(output_dir) / "shot_division.json"
    if not shot_list_path.exists():
        raise RuntimeError(
            f"No existing shot list found at {shot_list_path}. Run --mode full first."
        )

    import json
    with open(shot_list_path, encoding="utf-8") as f:
        shot_list = json.load(f)

    # Re-parse screenplay for scene and beat context
    raw_text = extract_text(script_path)
    screenplay_text = convert_to_screenplay(raw_text, verbose=verbose)
    scenes = parse_script(screenplay_text, verbose=verbose)

    preproduction = load_preproduction(preproduction_sheet_id, verbose=verbose)
    beats = time_scenes(scenes, verbose=verbose)
    rows = map_shots_to_beats(beats, shot_list, verbose=verbose)
    reference_contexts = interpret_references(preproduction.references, verbose=verbose)
    project_settings = get_project_settings(shot_division_sheet_id, verbose=verbose)
    rows = build_prompts(rows, preproduction, reference_contexts, project_settings, verbose=verbose)

    write_rows(shot_division_sheet_id, rows, verbose=verbose)
    save_hashes(rows, Path(script_path).stem)

    _log(verbose, f"Update complete: {len(rows)} rows rebuilt.")
    return rows


def run_regenerate(
    script_path: str,
    preproduction_sheet_id: str,
    shot_division_sheet_id: str,
    verbose: bool = False,
) -> list[SheetRow]:
    """
    Detect rows changed by humans → rebuild Col O → regenerate images for changed rows.
    Only re-generates images where an image already exists (Col Q non-empty).
    """
    run_id = Path(script_path).stem
    saved_hashes = load_hashes(run_id)

    current_records = read_rows(shot_division_sheet_id, verbose=verbose)
    current_rows = rows_from_sheet_records(current_records)
    dirty_rows = find_dirty_rows(current_rows, saved_hashes)

    if not dirty_rows:
        _log(verbose, "No changed rows detected.")
        return current_rows

    _log(verbose, f"Found {len(dirty_rows)} changed row(s). Rebuilding prompts...")

    preproduction = load_preproduction(preproduction_sheet_id, verbose=verbose)
    reference_contexts = interpret_references(preproduction.references, verbose=verbose)
    project_settings = get_project_settings(shot_division_sheet_id, verbose=verbose)

    for row in dirty_rows:
        new_prompt = rebuild_prompt_for_row(
            row, preproduction, reference_contexts, project_settings, verbose=verbose
        )
        row.ai_base_prompt = new_prompt

        # Regenerate image only if one already exists
        if row.drive_image_link:
            shot_data = row.shot_data or {}
            negative = shot_data.get("image_prompt_negative", "")
            new_url = generate_image(
                prompt=row.effective_prompt(),
                negative_prompt=negative,
                shot_id=row.shot_id,
                verbose=verbose,
            )
            row.drive_image_link = new_url
            update_image_columns(shot_division_sheet_id, row.row_id, new_url, verbose=verbose)

    save_hashes(current_rows, run_id)
    _log(verbose, f"Regeneration complete: {len(dirty_rows)} rows updated.")
    return current_rows


def run_generate(
    shot_division_sheet_id: str,
    verbose: bool = False,
) -> int:
    """
    Generate images only for approved rows (Col S = TRUE) with empty Col Q.
    Safe to run multiple times — already-generated rows are always skipped.

    Returns the number of images generated.
    """
    approved_row_ids = read_approved_rows(shot_division_sheet_id, verbose=verbose)

    if not approved_row_ids:
        _log(verbose, "No approved rows awaiting image generation.")
        return 0

    _log(verbose, f"Generating images for {len(approved_row_ids)} approved row(s)...")

    records = read_rows(shot_division_sheet_id, verbose=verbose)
    rows_by_id = {i + 2: r for i, r in enumerate(records)}

    generated = 0
    for row_id in approved_row_ids:
        record = rows_by_id.get(row_id, {})
        prompt = str(record.get("Human Override", "") or record.get("AI Base Prompt", ""))
        negative = ""  # Negative prompt not currently stored in sheet — use empty
        shot_id = str(record.get("Shot ID", f"row_{row_id}"))

        if not prompt:
            if verbose:
                print(f"  [Generate] Row {row_id}: no prompt found — skipping.")
            continue

        url = generate_image(
            prompt=prompt,
            negative_prompt=negative,
            shot_id=shot_id,
            verbose=verbose,
        )
        update_image_columns(shot_division_sheet_id, row_id, url, verbose=verbose)
        generated += 1

    _log(verbose, f"Image generation complete: {generated} image(s) created.")
    return generated


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _log(verbose: bool, msg: str) -> None:
    if verbose:
        print(msg)
