#!/opt/homebrew/bin/python3
"""
Pre-production Google Sheet reader.
Reads Characters, Locations, Costumes, and References tabs from the pre-production sheet.
Runs in mock mode when USE_MOCK_SHEETS=true or credentials are not available.
"""

import os
from dataclasses import dataclass, field


@dataclass
class CharacterInfo:
    character_id: str
    name: str
    description: str
    arc_notes: str
    image_urls: list[str]
    notes: str


@dataclass
class LocationInfo:
    location_id: str
    name: str
    int_ext: str
    description: str
    time_period: str
    image_urls: list[str]
    notes: str


@dataclass
class CostumeInfo:
    costume_id: str
    character: str
    scene_range_start: int
    scene_range_end: int
    description: str
    image_urls: list[str]
    notes: str


@dataclass
class ReferenceInfo:
    reference_id: str
    shot_range: str        # Free text, e.g. "21-28" or "warehouse sequence"
    description: str       # Free text — what to apply and how
    media_urls: list[str]  # Google Drive URLs (images or videos)
    notes: str


@dataclass
class PreProductionData:
    characters: list[CharacterInfo] = field(default_factory=list)
    locations: list[LocationInfo] = field(default_factory=list)
    costumes: list[CostumeInfo] = field(default_factory=list)
    references: list[ReferenceInfo] = field(default_factory=list)

    def get_character(self, name: str) -> CharacterInfo | None:
        """Find a character by name (case-insensitive partial match)."""
        name_lower = name.lower()
        for char in self.characters:
            if name_lower in char.name.lower():
                return char
        return None

    def get_location(self, name: str) -> LocationInfo | None:
        """Find a location by name (case-insensitive partial match)."""
        name_lower = name.lower()
        for loc in self.locations:
            if name_lower in loc.name.lower():
                return loc
        return None

    def get_costume(self, character: str, scene_number: int) -> CostumeInfo | None:
        """Find costume for a character at a given scene number."""
        char_lower = character.lower()
        for costume in self.costumes:
            if char_lower in costume.character.lower():
                if costume.scene_range_start <= scene_number <= costume.scene_range_end:
                    return costume
        return None

    def get_references_for_shot(self, shot_number: int) -> list[ReferenceInfo]:
        """Return all references whose shot_range includes the given shot number."""
        matching = []
        for ref in self.references:
            if _shot_in_range(ref.shot_range, shot_number):
                matching.append(ref)
        return matching


def _shot_in_range(shot_range: str, shot_number: int) -> bool:
    """
    Check if shot_number falls within a free-text shot range.
    Handles: "21-28", "21–28", "21 to 28", "21, 22, 23", "shots 21-28"
    Returns False if the range cannot be parsed.
    """
    import re
    # Extract all integers from the range string
    nums = [int(x) for x in re.findall(r'\d+', shot_range)]
    if not nums:
        return False
    if len(nums) == 1:
        return nums[0] == shot_number
    # Treat as a range from min to max
    return min(nums) <= shot_number <= max(nums)


def load_preproduction(sheet_id: str, verbose: bool = False) -> PreProductionData:
    """
    Load pre-production data from the Google Sheet.
    Falls back to mock mode if USE_MOCK_SHEETS=true or credentials are missing.

    Args:
        sheet_id: Google Sheet ID of the pre-production sheet.
        verbose: Print progress.

    Returns:
        PreProductionData instance.
    """
    use_mock = os.environ.get("USE_MOCK_SHEETS", "true").lower() == "true"
    credentials_path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")

    if use_mock or not credentials_path or not os.path.exists(credentials_path):
        if verbose:
            print("  [PreProd Reader] Running in MOCK mode (no Google credentials).")
        return PreProductionData()

    return _load_from_sheet(sheet_id, verbose)


def _load_from_sheet(sheet_id: str, verbose: bool) -> PreProductionData:
    """Load data from the actual Google Sheet."""
    try:
        import gspread
        from google.oauth2.service_account import Credentials
    except ImportError:
        raise RuntimeError(
            "gspread and google-auth are required. Run: pip install gspread google-auth"
        )

    creds_path = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets.readonly",
        "https://www.googleapis.com/auth/drive.readonly",
    ]
    creds = Credentials.from_service_account_file(creds_path, scopes=scopes)
    client = gspread.authorize(creds)
    sheet = client.open_by_key(sheet_id)

    data = PreProductionData()

    # --- Characters tab ---
    try:
        ws = sheet.worksheet("Characters")
        records = ws.get_all_records()
        for r in records:
            image_urls = _extract_urls(r, ["Image 1", "Image 2", "Image 3", "Image 4", "Image 5", "Image 6"])
            data.characters.append(CharacterInfo(
                character_id=str(r.get("Character ID", "")),
                name=str(r.get("Character Name", "")),
                description=str(r.get("Physical Description", "")),
                arc_notes=str(r.get("Character Arc Notes", "")),
                image_urls=image_urls,
                notes=str(r.get("Notes", "")),
            ))
    except gspread.WorksheetNotFound:
        if verbose:
            print("  [PreProd Reader] 'Characters' tab not found — skipping.")

    # --- Locations tab ---
    try:
        ws = sheet.worksheet("Locations")
        records = ws.get_all_records()
        for r in records:
            image_urls = _extract_urls(r, ["Image 1", "Image 2", "Image 3"])
            data.locations.append(LocationInfo(
                location_id=str(r.get("Location ID", "")),
                name=str(r.get("Location Name", "")),
                int_ext=str(r.get("INT / EXT", "INT")),
                description=str(r.get("Physical Description", "")),
                time_period=str(r.get("Time Period", "Contemporary")),
                image_urls=image_urls,
                notes=str(r.get("Notes", "")),
            ))
    except gspread.WorksheetNotFound:
        if verbose:
            print("  [PreProd Reader] 'Locations' tab not found — skipping.")

    # --- Costumes tab ---
    try:
        ws = sheet.worksheet("Costumes")
        records = ws.get_all_records()
        for r in records:
            image_urls = _extract_urls(r, ["Image 1", "Image 2", "Image 3"])
            scene_range = str(r.get("Scene Range", "1-999"))
            start, end = _parse_scene_range(scene_range)
            data.costumes.append(CostumeInfo(
                costume_id=str(r.get("Costume ID", "")),
                character=str(r.get("Character", "")),
                scene_range_start=start,
                scene_range_end=end,
                description=str(r.get("Costume Description", "")),
                image_urls=image_urls,
                notes=str(r.get("Notes", "")),
            ))
    except gspread.WorksheetNotFound:
        if verbose:
            print("  [PreProd Reader] 'Costumes' tab not found — skipping.")

    # --- References tab ---
    try:
        ws = sheet.worksheet("References")
        records = ws.get_all_records()
        for r in records:
            media_urls_raw = str(r.get("Media Links", ""))
            media_urls = [u.strip() for u in media_urls_raw.split(",") if u.strip()]
            data.references.append(ReferenceInfo(
                reference_id=str(r.get("Reference ID", "")),
                shot_range=str(r.get("Shot Range", "")),
                description=str(r.get("Description", "")),
                media_urls=media_urls,
                notes=str(r.get("Notes", "")),
            ))
    except gspread.WorksheetNotFound:
        if verbose:
            print("  [PreProd Reader] 'References' tab not found — skipping.")

    if verbose:
        print(
            f"  [PreProd Reader] Loaded: {len(data.characters)} characters, "
            f"{len(data.locations)} locations, {len(data.costumes)} costumes, "
            f"{len(data.references)} references."
        )

    return data


def _extract_urls(record: dict, keys: list[str]) -> list[str]:
    """Extract non-empty URL values from a record for a list of keys."""
    urls = []
    for key in keys:
        val = str(record.get(key, "")).strip()
        if val and val.startswith("http"):
            urls.append(val)
    return urls


def _parse_scene_range(scene_range: str) -> tuple[int, int]:
    """Parse '1-12' or '1' into (start, end). Defaults to (1, 999)."""
    import re
    nums = [int(x) for x in re.findall(r'\d+', scene_range)]
    if not nums:
        return 1, 999
    if len(nums) == 1:
        return nums[0], nums[0]
    return min(nums), max(nums)
