#!/opt/homebrew/bin/python3
"""
Google Sheets integration for the Shot Division sheet.
Reads and writes all 22 columns (A–V) of the Shot Division tab.
Runs in mock mode when USE_MOCK_SHEETS=true.

Column Layout (A=1 ... V=22):
A  beat_text              B  shot_id             C  shot_type
D  lens                   E  aperture            F  camera_movement
G  camera_angle           H  lighting_setup      I  colour_temperature
J  mood                   K  narrative_function  L  characters_in_frame
M  costume_notes          N  agent_consensus     O  ai_base_prompt
P  human_override_prompt  Q  drive_image_link    R  =IMAGE() formula
S  approved (checkbox)    T  animation_1         U  animation_2
V  animation_3
"""

import os
from pathlib import Path
from engine.shot_mapper import SheetRow

# Column index → letter mapping (1-based)
_COL = {i: chr(64 + i) for i in range(1, 23)}  # A=1 ... V=22

HEADER_ROW = [
    "Script Beat (2s)",    # A
    "Shot ID",             # B
    "Shot Type",           # C
    "Lens",                # D
    "Aperture / DOF",      # E
    "Camera Movement",     # F
    "Camera Angle",        # G
    "Lighting Setup",      # H
    "Colour Temperature",  # I
    "Mood",                # J
    "Narrative Function",  # K
    "Characters in Frame", # L
    "Costume Notes",       # M
    "Agent Consensus",     # N
    "AI Base Prompt",      # O
    "Human Override",      # P
    "Image Link",          # Q
    "Image Preview",       # R
    "Approved",            # S
    "Animation 1",         # T
    "Animation 2",         # U
    "Animation 3",         # V
]

SHOT_DIVISION_TAB = "Shot Division"
SETTINGS_TAB = "Project Settings"
DEBATE_LOG_TAB = "Debate Log"


def write_rows(
    sheet_id: str,
    rows: list[SheetRow],
    verbose: bool = False,
) -> None:
    """
    Write all SheetRow objects to the Shot Division tab.
    Clears existing data (rows 2+) before writing, preserving the header.

    Args:
        sheet_id: Google Sheet ID.
        rows: List of SheetRow objects.
        verbose: Print progress.
    """
    use_mock = _use_mock()
    if use_mock:
        _mock_write_rows(rows, verbose)
        return
    _real_write_rows(sheet_id, rows, verbose)


def read_rows(sheet_id: str, verbose: bool = False) -> list[dict]:
    """
    Read all data rows from the Shot Division tab.
    Returns a list of dicts keyed by header name.
    """
    use_mock = _use_mock()
    if use_mock:
        if verbose:
            print("  [Sheet Manager MOCK] read_rows — returning empty list.")
        return []
    return _real_read_rows(sheet_id, verbose)


def update_image_columns(
    sheet_id: str,
    row_id: int,
    drive_url: str,
    verbose: bool = False,
) -> None:
    """
    Write the Drive URL to Col Q and =IMAGE() formula to Col R for a single row.

    Args:
        sheet_id: Google Sheet ID.
        row_id: 1-based row number (header = 1, first data row = 2).
        drive_url: Google Drive direct-access URL.
        verbose: Print progress.
    """
    use_mock = _use_mock()
    if use_mock:
        if verbose:
            print(f"  [Sheet Manager MOCK] update_image_columns row {row_id}: {drive_url}")
        return
    _real_update_image_columns(sheet_id, row_id, drive_url, verbose)


def read_approved_rows(sheet_id: str, verbose: bool = False) -> list[int]:
    """
    Return the row IDs (1-based) where Col S (Approved) is TRUE and Col Q (image link) is empty.
    These are the rows that need image generation.
    """
    use_mock = _use_mock()
    if use_mock:
        if verbose:
            print("  [Sheet Manager MOCK] read_approved_rows — returning empty list.")
        return []
    return _real_read_approved_rows(sheet_id, verbose)


def write_debate_log(
    sheet_id: str,
    debate_text: str,
    verbose: bool = False,
) -> None:
    """Write the full debate transcript to the Debate Log tab."""
    use_mock = _use_mock()
    if use_mock:
        if verbose:
            print("  [Sheet Manager MOCK] write_debate_log — skipping.")
        return
    _real_write_debate_log(sheet_id, debate_text, verbose)


def get_project_settings(sheet_id: str, verbose: bool = False) -> dict:
    """
    Read the Project Settings tab and return its contents as a dict.
    Returns defaults if mock mode or tab not found.
    """
    use_mock = _use_mock()
    if use_mock:
        return _default_settings()
    return _real_get_project_settings(sheet_id, verbose)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _use_mock() -> bool:
    mock_flag = os.environ.get("USE_MOCK_SHEETS", "true").lower() == "true"
    creds_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    return mock_flag or not creds_path or not Path(creds_path).exists()


def _get_gspread_client():
    try:
        import gspread
        from google.oauth2.service_account import Credentials
    except ImportError:
        raise RuntimeError("gspread and google-auth are required. Run: pip install gspread google-auth")

    creds_path = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    return gspread.authorize(creds)


def _row_to_values(row: SheetRow) -> list:
    """Convert a SheetRow to a 22-element list for writing to the sheet."""
    return [
        row.beat_text,                                   # A
        row.shot_id,                                     # B
        row.shot_type,                                   # C
        row.lens,                                        # D
        row.aperture,                                    # E
        row.camera_movement,                             # F
        row.camera_angle,                                # G
        row.lighting_setup,                              # H
        row.colour_temperature,                          # I
        row.mood,                                        # J
        row.narrative_function,                          # K
        row.characters_in_frame,                         # L
        row.costume_notes,                               # M
        row.agent_consensus_summary,                     # N
        row.ai_base_prompt,                              # O
        row.human_override_prompt,                       # P
        row.drive_image_link,                            # Q
        f"=IMAGE(Q{row.row_id})" if row.drive_image_link else "",  # R
        False,                                           # S (Approved checkbox — starts unchecked)
        row.animation_1,                                 # T
        row.animation_2,                                 # U
        row.animation_3,                                 # V
    ]


def _mock_write_rows(rows: list[SheetRow], verbose: bool) -> None:
    """Save rows to a local JSON file for inspection."""
    import json
    from dataclasses import asdict

    out_path = Path("data/mock_sheet_rows.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    serialisable = []
    for row in rows:
        d = {
            "row_id": row.row_id,
            "beat_text": row.beat_text,
            "shot_id": row.shot_id,
            "shot_type": row.shot_type,
            "lens": row.lens,
            "aperture": row.aperture,
            "camera_movement": row.camera_movement,
            "camera_angle": row.camera_angle,
            "lighting_setup": row.lighting_setup,
            "colour_temperature": row.colour_temperature,
            "mood": row.mood,
            "narrative_function": row.narrative_function,
            "characters_in_frame": row.characters_in_frame,
            "costume_notes": row.costume_notes,
            "agent_consensus_summary": row.agent_consensus_summary,
            "ai_base_prompt": row.ai_base_prompt,
            "approved": row.approved,
            "row_hash": row.row_hash,
        }
        serialisable.append(d)

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(serialisable, f, indent=2, ensure_ascii=False)

    if verbose:
        print(f"  [Sheet Manager MOCK] Wrote {len(rows)} rows to {out_path}")


def _real_write_rows(sheet_id: str, rows: list[SheetRow], verbose: bool) -> None:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)

    try:
        ws = sheet.worksheet(SHOT_DIVISION_TAB)
    except Exception:
        ws = sheet.add_worksheet(title=SHOT_DIVISION_TAB, rows=len(rows) + 5, cols=22)

    # Write header
    ws.update("A1:V1", [HEADER_ROW])

    if not rows:
        if verbose:
            print("  [Sheet Manager] No rows to write.")
        return

    # Write data rows
    all_values = [_row_to_values(row) for row in rows]
    start_row = 2
    end_row = start_row + len(rows) - 1
    ws.update(f"A{start_row}:V{end_row}", all_values)

    # Format Col S as checkboxes
    ws.format(f"S{start_row}:S{end_row}", {"dataValidation": {
        "condition": {"type": "BOOLEAN"},
        "showCustomUi": True,
    }})

    if verbose:
        print(f"  [Sheet Manager] Wrote {len(rows)} rows to '{SHOT_DIVISION_TAB}'.")


def _real_read_rows(sheet_id: str, verbose: bool) -> list[dict]:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)
    ws = sheet.worksheet(SHOT_DIVISION_TAB)
    records = ws.get_all_records()
    if verbose:
        print(f"  [Sheet Manager] Read {len(records)} rows.")
    return records


def _real_update_image_columns(
    sheet_id: str, row_id: int, drive_url: str, verbose: bool
) -> None:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)
    ws = sheet.worksheet(SHOT_DIVISION_TAB)
    ws.update(f"Q{row_id}", [[drive_url]])
    ws.update(f"R{row_id}", [[f"=IMAGE(Q{row_id})"]])
    if verbose:
        print(f"  [Sheet Manager] Updated image columns for row {row_id}.")


def _real_read_approved_rows(sheet_id: str, verbose: bool) -> list[int]:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)
    ws = sheet.worksheet(SHOT_DIVISION_TAB)

    # Get Col S (approved) and Col Q (image link) values
    s_values = ws.col_values(19)  # Col S = column 19
    q_values = ws.col_values(17)  # Col Q = column 17

    approved_rows = []
    for i, (approved, image_link) in enumerate(zip(s_values[1:], q_values[1:]), start=2):
        if str(approved).upper() in ("TRUE", "1", "YES") and not str(image_link).strip():
            approved_rows.append(i)

    if verbose:
        print(f"  [Sheet Manager] Found {len(approved_rows)} approved rows needing images.")
    return approved_rows


def _real_write_debate_log(sheet_id: str, debate_text: str, verbose: bool) -> None:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)

    try:
        ws = sheet.worksheet(DEBATE_LOG_TAB)
        ws.clear()
    except Exception:
        ws = sheet.add_worksheet(title=DEBATE_LOG_TAB, rows=5000, cols=2)

    # Write as line-by-line rows in column A
    lines = debate_text.split("\n")
    ws.update("A1", [[line] for line in lines])
    if verbose:
        print(f"  [Sheet Manager] Wrote debate log ({len(lines)} lines).")


def _real_get_project_settings(sheet_id: str, verbose: bool) -> dict:
    gc = _get_gspread_client()
    sheet = gc.open_by_key(sheet_id)
    try:
        ws = sheet.worksheet(SETTINGS_TAB)
        records = ws.get_all_records()
        settings = {str(r.get("Setting", "")): str(r.get("Value", "")) for r in records}
        if verbose:
            print(f"  [Sheet Manager] Loaded {len(settings)} project settings.")
        return settings
    except Exception:
        if verbose:
            print("  [Sheet Manager] Project Settings tab not found — using defaults.")
        return _default_settings()


def _default_settings() -> dict:
    return {
        "global_style_suffix": "cinematic, photorealistic, professional film production",
        "aspect_ratio": "2.39:1",
        "film_stock": "ARRI Alexa 35",
        "global_negative_prompt": "cartoon, illustration, watermark, text, logo, blurry",
    }
