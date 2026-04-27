#!/opt/homebrew/bin/python3
"""
Change Detector: compares current sheet row hashes against saved hashes
to identify rows that have been modified by a human since the last run.
"""

import json
import hashlib
from pathlib import Path

from engine.shot_mapper import SheetRow

_HASH_DIR = Path("data/row_hashes")


def save_hashes(rows: list[SheetRow], run_id: str) -> None:
    """
    Save row hashes after a full pipeline run.

    Args:
        rows: The SheetRow objects with computed row_hash values.
        run_id: A unique identifier for this run (e.g., shot division filename or timestamp).
    """
    _HASH_DIR.mkdir(parents=True, exist_ok=True)
    hash_map = {row.row_id: row.row_hash for row in rows}
    path = _HASH_DIR / f"{run_id}_hashes.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(hash_map, f, indent=2)


def load_hashes(run_id: str) -> dict[int, str]:
    """
    Load previously saved row hashes.

    Returns:
        Dict mapping row_id → hash string.
        Empty dict if no saved hashes found.
    """
    path = _HASH_DIR / f"{run_id}_hashes.json"
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {int(k): str(v) for k, v in raw.items()}


def find_dirty_rows(
    current_rows: list[SheetRow],
    saved_hashes: dict[int, str],
) -> list[SheetRow]:
    """
    Compare current row hashes against saved hashes.
    Returns rows where the hash has changed (i.e., human edits detected).

    A row is dirty if:
    - Its row_id exists in saved_hashes AND its current hash differs.
    - Its row_id does NOT exist in saved_hashes (new row).

    Args:
        current_rows: Current SheetRow objects (hashes recomputed from sheet data).
        saved_hashes: Previously saved hash map from load_hashes().

    Returns:
        List of SheetRow objects that need prompt rebuild and image regeneration.
    """
    dirty: list[SheetRow] = []
    for row in current_rows:
        current_hash = row.compute_hash()
        saved_hash = saved_hashes.get(row.row_id)
        if saved_hash is None or current_hash != saved_hash:
            row.row_hash = current_hash
            dirty.append(row)
    return dirty


def rows_from_sheet_records(records: list[dict]) -> list[SheetRow]:
    """
    Reconstruct SheetRow objects from raw Google Sheet records (as returned by
    sheet_manager.read_rows). Computes hashes from the current values.

    Args:
        records: List of dicts from sheet_manager.read_rows().

    Returns:
        List of SheetRow objects with row_hash populated.
    """
    rows: list[SheetRow] = []
    for i, r in enumerate(records):
        row_id = i + 2  # Row 1 is header
        row = SheetRow(
            row_id=row_id,
            beat_text=str(r.get("Script Beat (2s)", "")),
            shot_id=str(r.get("Shot ID", "")),
            shot_type=str(r.get("Shot Type", "")),
            lens=str(r.get("Lens", "")),
            aperture=str(r.get("Aperture / DOF", "")),
            camera_movement=str(r.get("Camera Movement", "")),
            camera_angle=str(r.get("Camera Angle", "")),
            lighting_setup=str(r.get("Lighting Setup", "")),
            colour_temperature=str(r.get("Colour Temperature", "")),
            mood=str(r.get("Mood", "")),
            narrative_function=str(r.get("Narrative Function", "")),
            characters_in_frame=str(r.get("Characters in Frame", "")),
            costume_notes=str(r.get("Costume Notes", "")),
            agent_consensus_summary=str(r.get("Agent Consensus", "")),
            ai_base_prompt=str(r.get("AI Base Prompt", "")),
            human_override_prompt=str(r.get("Human Override", "")),
            drive_image_link=str(r.get("Image Link", "")),
            approved=str(r.get("Approved", "")).upper() in ("TRUE", "1", "YES"),
            animation_1=str(r.get("Animation 1", "")),
            animation_2=str(r.get("Animation 2", "")),
            animation_3=str(r.get("Animation 3", "")),
        )
        row.row_hash = row.compute_hash()
        rows.append(row)
    return rows
