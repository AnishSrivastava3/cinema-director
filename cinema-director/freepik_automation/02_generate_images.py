#!/usr/bin/env python3
"""
PHASE 2: Generate images for shot-division rows using Freepik.

Reads each row from the target sheet, builds a cinematic prompt,
selects the matching character from Freepik's "My Characters" for face consistency,
generates images, downloads full-res via API, uploads to Drive, and writes links
back to the sheet.

Usage:
  uv run --with playwright,requests python3 02_generate_images.py
  uv run --with playwright,requests python3 02_generate_images.py --dry-run
  uv run --with playwright,requests python3 02_generate_images.py --start 171 --end 200
  uv run --with playwright,requests python3 02_generate_images.py --no-char

Prerequisites:
  - Run `01_create_characters.py` first to create characters on Freepik
  - Freepik session active: run 00_freepik_login.py from Nitro Automation
  - Google auth: `uvx gws-cli auth`
"""
import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(line_buffering=True)

# ─── Config ──────────────────────────────────────────────────────────────────
CONFIG = json.loads(Path("config.json").read_text())

TARGET_SHEET = CONFIG["target_sheet_id"]
TARGET_TAB = CONFIG["target_tab"]
DRIVE_FOLDER_ID = CONFIG["drive_folder_id"]
PROFILE_DIR = CONFIG["freepik_profile_dir"]
BRAVE_PATH = CONFIG["brave_path"]
MODEL = CONFIG.get("model", "Nano Banana Pro")

GENERATOR_URL = "https://www.freepik.com/pikaso/ai-image-generator"
HISTORY_URL = "https://www.freepik.com/pikaso/projects/history"
HISTORY_API = (
    "https://www.freepik.com/pikaso/api/projects/files/recent"
    "?page={page}&per_page=50"
    "&exclude_tool_name%5B%5D=upload&exclude_tool_name%5B%5D=video"
)

IMAGES_DIR = Path("generated_images")
IMAGES_DIR.mkdir(exist_ok=True)

# ─── Freepik character name mapping ─────────────────────────────────────────
# Maps lowercase dialogue labels → Freepik My Characters single-word names.
# Provide via config.json key "freepik_name_map_lower". Example:
#   "freepik_name_map_lower": {"jane doe": "Jane", "jane": "Jane"}
FREEPIK_NAME_MAP = CONFIG.get("freepik_name_map_lower", {})


def get_freepik_name(character_label):
    """Map a sheet character label to its Freepik My Characters name."""
    if not character_label:
        return ""
    label = character_label.strip().lower()
    if label in ("ps", "ps1", "ps2", ""):
        return ""
    return FREEPIK_NAME_MAP.get(label, "")


# ─── Costume data (loaded from source sheet) ────────────────────────────────
# Structured as ordered list to support "Continue" and "Same as row X" chains
COSTUME_DATA = []  # list of {row_idx, scene_heading, character, description}


def load_costumes():
    """Load costume data from source sheet, resolving continuation chains."""
    global COSTUME_DATA
    rows = gws_read(CONFIG["source_sheet_id"], "'COSTUMES'!A1:F200")
    if not rows:
        return

    raw_entries = []
    current_scene = ""
    for i, row in enumerate(rows[1:], start=1):
        if not row:
            continue
        if row[0].strip():
            current_scene = row[0].strip()
        character = row[2].strip() if len(row) > 2 else ""
        description = row[3].strip() if len(row) > 3 else ""
        if character:
            raw_entries.append({
                "row_idx": i,
                "scene_heading": current_scene,
                "character": character,
                "raw_description": description,
            })

    # Resolve "Continue", "Same as row X", "continuous as X" chains
    for entry in raw_entries:
        desc = entry["raw_description"]
        desc_lower = desc.lower().strip()
        char_lower = entry["character"].lower().strip()

        if not desc or desc_lower in ("continue", "continue from previous scene", ""):
            # Find most recent entry for same character before this row
            resolved = ""
            for prev in reversed(raw_entries):
                if prev["row_idx"] >= entry["row_idx"]:
                    continue
                if _char_matches(prev["character"], char_lower):
                    prev_desc = prev.get("resolved_description", prev["raw_description"])
                    if prev_desc and prev_desc.lower().strip() not in ("continue", ""):
                        resolved = prev_desc
                        break
            entry["resolved_description"] = resolved
        elif "same as row" in desc_lower or "continue from row" in desc_lower or "continuous  as" in desc_lower or "contiuous  as" in desc_lower:
            # Extract row number reference
            ref_match = re.search(r'(?:row|as)\s*(\d+)', desc_lower)
            if ref_match:
                ref_row = int(ref_match.group(1))
                # Find entry at that row
                for prev in raw_entries:
                    if prev["row_idx"] == ref_row:
                        ref_char = prev["character"].lower().strip()
                        # Match same character at that row, or any entry at that row
                        if _char_matches(ref_char, char_lower) or prev["row_idx"] == ref_row:
                            prev_desc = prev.get("resolved_description", prev["raw_description"])
                            entry["resolved_description"] = prev_desc
                            break
                if "resolved_description" not in entry:
                    entry["resolved_description"] = desc
            else:
                entry["resolved_description"] = desc
        else:
            entry["resolved_description"] = desc

    COSTUME_DATA.clear()
    for entry in raw_entries:
        resolved = entry.get("resolved_description", entry["raw_description"])
        if resolved and resolved.lower().strip() not in ("continue", ""):
            COSTUME_DATA.append({
                "row_idx": entry["row_idx"],
                "scene_heading": entry["scene_heading"],
                "character": entry["character"],
                "description": resolved,
            })

    print(f"Loaded {len(COSTUME_DATA)} costume entries (with continuations resolved)")


def _char_matches(name_a, name_b):
    """Fuzzy character name match — handles short name vs. full name (e.g., 'Jane' vs 'Jane Doe')."""
    a = name_a.lower().strip().split()[0] if name_a.strip() else ""
    b = name_b.lower().strip().split()[0] if name_b.strip() else ""
    return a and b and (a == b or a in name_b.lower() or b in name_a.lower())


def _normalize_scene(heading):
    """Normalize a scene heading for fuzzy matching."""
    h = heading.lower().strip().strip("[]() \n")
    # Remove SC N / prefix
    h = re.sub(r'^sc\s*\d+\s*/\s*', '', h)
    h = re.sub(r'^flash\s*/\s*', '', h)
    # Remove INT./EXT./Interior/Exterior prefix (must handle "interior," and "int.")
    h = re.sub(r'^(interior|exterior|int\.?|ext\.?)\s*[,.\s]*', '', h)
    # Remove character lists after / (e.g., "/HAZEL, LANDON MORGAN")
    # But only if the part after / looks like character names (uppercase words)
    h = re.sub(r'\s*/\s*[A-Z][A-Z\s,]+$', '', h, flags=re.IGNORECASE)
    # Remove time of day suffixes
    h = re.sub(r'\s*[—\-,]\s*(morning|afternoon|evening|night|dawn|dusk|day)\s*$', '', h)
    # Also remove standalone time at end
    h = re.sub(r'\s+(morning|afternoon|evening|night|dawn|dusk|day)\s*$', '', h)
    # Clean up punctuation and whitespace
    h = re.sub(r'[,\[\]()]', ' ', h)
    return re.sub(r'\s+', ' ', h).strip(" ,—-/")


def get_costume(character, scene_heading):
    """Find costume description for character in a given scene.
    Uses normalized scene matching for consistency across naming variations."""
    char_lower = character.lower().strip()
    scene_norm = _normalize_scene(scene_heading) if scene_heading else ""

    # First: exact scene + character match
    for c in COSTUME_DATA:
        c_scene_norm = _normalize_scene(c["scene_heading"])
        if _char_matches(c["character"], char_lower) and scene_norm and c_scene_norm == scene_norm:
            return c["description"]

    # Second: fuzzy scene match (key location words overlap)
    if scene_norm:
        scene_words = set(scene_norm.split()) - {"the", "a", "an", "of", "in"}
        best_match = ""
        best_overlap = 0
        for c in COSTUME_DATA:
            if not _char_matches(c["character"], char_lower):
                continue
            c_words = set(_normalize_scene(c["scene_heading"]).split()) - {"the", "a", "an", "of", "in"}
            overlap = len(scene_words & c_words)
            if overlap > best_overlap:
                best_overlap = overlap
                best_match = c["description"]
        if best_match and best_overlap >= 2:
            return best_match

    # Third: most recent entry for this character (fallback)
    for c in reversed(COSTUME_DATA):
        if _char_matches(c["character"], char_lower):
            return c["description"]

    return ""


# ─── Location reference data (loaded from source sheet) ─────────────────────
LOCATION_DATA = []  # list of {scene_heading, normalized, image_url}
LOCATION_CACHE_DIR = Path("location_cache")


def load_locations():
    """Load location reference images from source sheet LOCATIONS tab."""
    global LOCATION_DATA
    LOCATION_CACHE_DIR.mkdir(exist_ok=True)
    rows = gws_read(CONFIG["source_sheet_id"], "'LOCATIONS'!A1:F50")
    if not rows:
        print("WARNING: Could not load LOCATIONS tab")
        return

    for row in rows[1:]:
        if not row:
            continue
        heading = row[0].strip() if row[0] else ""
        image_url = row[4].strip() if len(row) > 4 else ""
        if heading and image_url:
            LOCATION_DATA.append({
                "scene_heading": heading,
                "normalized": _normalize_scene(heading),
                "image_url": image_url,
            })

    print(f"Loaded {len(LOCATION_DATA)} location references")


def get_location_ref(scene_heading):
    """Find the best matching location reference image URL for a scene heading.
    Returns (image_url, location_heading) or ('', '') if no match."""
    if not scene_heading or not LOCATION_DATA:
        return "", ""

    scene_norm = _normalize_scene(scene_heading)
    scene_words = set(scene_norm.split()) - {"the", "a", "an", "of", "in", "and"}

    best_url = ""
    best_heading = ""
    best_overlap = 0

    for loc in LOCATION_DATA:
        loc_words = set(loc["normalized"].split()) - {"the", "a", "an", "of", "in", "and"}
        overlap = len(scene_words & loc_words)
        if overlap > best_overlap:
            best_overlap = overlap
            best_url = loc["image_url"]
            best_heading = loc["scene_heading"]

    # Require at least 2 matching words for a valid match
    if best_overlap >= 2:
        return best_url, best_heading
    return "", ""


def download_location_image(image_url):
    """Download location reference image to local cache. Returns local file path."""
    import hashlib
    import urllib.request
    import ssl

    url_hash = hashlib.md5(image_url.encode()).hexdigest()[:12]
    # Determine extension from URL
    ext = ".png"
    if ".jpg" in image_url or ".jpeg" in image_url:
        ext = ".jpg"
    elif ".webp" in image_url:
        ext = ".webp"

    cached_path = LOCATION_CACHE_DIR / f"loc_{url_hash}{ext}"
    if cached_path.exists() and cached_path.stat().st_size > 1000:
        return cached_path

    try:
        ctx = ssl.create_default_context()
        req = urllib.request.Request(image_url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        })
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            data = resp.read()
            cached_path.write_bytes(data)
            print(f"    Cached location ref: {cached_path.name} ({len(data)//1024} KB)")
            return cached_path
    except Exception as e:
        print(f"    WARNING: Could not download location ref: {e}")
        return None


# ─── Content moderation softener ─────────────────────────────────────────────
SOFTEN_MAP = {
    "blood": "crimson", "bloody": "intense", "kill": "defeat",
    "killed": "defeated", "death": "fate", "dead": "fallen",
    "violent": "dramatic", "violence": "tension", "fight": "confrontation",
    "murder": "incident", "weapon": "object", "gun": "device",
    "knife": "blade", "stab": "strike", "wound": "mark",
    "scream": "cry out", "torture": "suffering", "abuse": "mistreatment",
    "rage": "intensity", "hatred": "resentment", "revenge": "justice",
    "destroy": "shatter", "attack": "confront", "threat": "tension",
    "scar": "mark", "bruise": "shadow",
}


def soften_prompt(prompt):
    softened = prompt
    for old, new in SOFTEN_MAP.items():
        softened = re.sub(rf'\b{old}\b', new, softened, flags=re.IGNORECASE)
    return softened


# ─── CHARACTER DATABASE ─────────────────────────────────────────────────────
CHARACTER_DB = {
    "hazel": {
        "desc": "young woman, early-mid 20s, fair skin, natural warm undertones, scar running down her throat",
        "traits": "determined, resilient, sharp intelligence behind soft eyes",
    },
    "landon": {
        "desc": "tall man, early-mid 30s, lean muscular build, small mole at corner of eye, strong jawline",
        "traits": "powerful, commanding, unreadable gaze, controlled intensity",
    },
    "caroline": {
        "desc": "young woman, early 20s, perfect blonde curls, refined features",
        "traits": "calculated elegance, cunning behind polished exterior",
    },
    "troy": {
        "desc": "wealthy man, late 40s-mid 50s, polished appearance, often holding drink",
        "traits": "authoritative, cold control, practiced charm masking darkness",
    },
    "katie": {
        "desc": "socialite woman, mid-late 40s, elegant, sharp features",
        "traits": "manipulative grace, territorial, venomous poise",
    },
    "ryan": {
        "desc": "man, mid-late 20s, clean-shaven, sharp features",
        "traits": "entitled, volatile beneath surface charm",
    },
    "jack": {
        "desc": "Black man, late 20s-early 30s, professional demeanor",
        "traits": "loyal, efficient, observant",
    },
    "ethan": {
        "desc": "Black man, early-mid 30s, warm presence",
        "traits": "reliable, easygoing, protective loyalty",
    },
    "jillian": {
        "desc": "elegant woman, late 40s-50s, refined European features",
        "traits": "scheming, sharp social intelligence",
    },
    "rachel": {
        "desc": "woman, late 20s, softly styled hair",
        "traits": "sharp wit, sardonic warmth",
    },
    "perez": {
        "desc": "man, 50s-60s, weathered face, intimidating presence",
        "traits": "ruthless businessman, cold pragmatism",
    },
    "adeline": {
        "desc": "nun in dark-brown habit with black veil, white cord-belt",
        "traits": "severe authority, cruel discipline",
    },
}


# ─── CINEMATIC PROMPT ENGINE ────────────────────────────────────────────────

# Track scene state for shot variety
_scene_state = {
    "last_scene": "",
    "shot_index": 0,       # cycles through shot patterns within a scene
    "last_character": "",
    "consecutive_same": 0,  # avoid same shot type repeated
}

# Emotion detection keywords
_EMOTION_MAP = {
    "power": ["power", "powerful", "feared", "authority", "commanded", "dominant", "loomed"],
    "vulnerability": ["froze", "trembl", "tears", "cry", "weak", "helpless", "small", "alone", "nowhere"],
    "tension": ["sharp", "tension", "silence", "stare", "confront", "between them", "unreadable"],
    "romance": ["kiss", "heart", "lips", "touch", "close", "warmth", "heat between", "beautiful", "handsome"],
    "shock": ["stopped cold", "couldn't believe", "widened", "short circuit", "stunned", "jaw dropped", "gasp"],
    "anger": ["rage", "fury", "snarl", "seethed", "slammed", "fist", "destroy", "hatred", "snapped"],
    "irony": ["amused", "irony", "wicked sense", "smirk", "hadn't even", "remarkably casual"],
    "revelation": ["realized", "discovered", "saw the name", "truth was", "there it was", "permanent ink"],
    "mystery": ["secret", "hidden", "mask", "shadow", "unknown", "stranger", "never found"],
    "sorrow": ["loss", "gone", "missed", "remember", "grave", "funeral", "forgotten", "never"],
    "determination": ["stood", "walked", "chosen herself", "plan", "wouldn't stop", "marched"],
}


def _detect_emotion(subtitle):
    """Detect the dominant emotion from subtitle text."""
    sub_lower = subtitle.lower()
    scores = {}
    for emotion, keywords in _EMOTION_MAP.items():
        score = sum(1 for kw in keywords if kw in sub_lower)
        if score > 0:
            scores[emotion] = score
    if not scores:
        return "neutral"
    return max(scores, key=scores.get)


def _parse_scene(scene_heading):
    """Extract location type, specific location, and time of day from scene heading."""
    if not scene_heading:
        return "interior", "", "day"
    h = scene_heading.upper()
    loc_type = "exterior" if ("EXT" in h or "EXTERIOR" in h) else "interior"
    # Time of day
    tod = "day"
    if "NIGHT" in h:
        tod = "night"
    elif "MORNING" in h or "DAWN" in h:
        tod = "morning"
    elif "AFTERNOON" in h:
        tod = "afternoon"
    elif "EVENING" in h or "DUSK" in h:
        tod = "evening"
    # Clean location name
    loc = scene_heading.strip("[]() ")
    # Remove SC N / prefix (e.g., "SC 9 / INT. COURTHOUSE — DAY")
    loc = re.sub(r'^SC\s*\d+\s*/\s*', '', loc, flags=re.IGNORECASE)
    loc = re.sub(r'^FLASH\s*/\s*', '', loc, flags=re.IGNORECASE)
    for prefix in ["INT.", "EXT.", "INTERIOR,", "EXTERIOR,", "INT ", "EXT "]:
        if loc.upper().startswith(prefix):
            loc = loc[len(prefix):].strip(" ,—-/")
    # Remove character lists after /
    if "/" in loc:
        loc = loc.split("/")[0].strip()
    # Remove time of day suffixes already captured
    loc = re.sub(r'\s*[—\-]\s*(MORNING|AFTERNOON|EVENING|NIGHT|DAWN|DUSK|DAY)\s*$',
                 '', loc, flags=re.IGNORECASE).strip()
    return loc_type, loc.strip(), tod


def _get_lighting(tod, emotion, loc_type):
    """Determine cinematic lighting based on time, emotion, and location."""
    base = {
        "morning": "warm golden morning light streaming through windows, soft volumetric rays, gentle lens flare",
        "afternoon": "bright natural light, high contrast with defined shadows, warm color temperature",
        "evening": "rich amber sunset glow, long dramatic shadows, warm-to-cool color transition",
        "night": "low-key dramatic lighting, warm practical lights in pools of darkness, deep shadows with rim light",
        "day": "natural diffused daylight, soft shadows, balanced exposure",
    }.get(tod, "natural cinematic lighting")

    # Emotion overrides
    if emotion == "tension":
        base += ", chiaroscuro contrast, harsh edge lighting"
    elif emotion == "romance":
        base = "soft diffused warm light, gentle bokeh highlights, intimate golden glow, candlelit warmth"
    elif emotion == "power":
        base += ", strong backlight creating authority silhouette, rim lighting on jaw and shoulders"
    elif emotion == "vulnerability":
        base = "cold muted light, overcast tones, single harsh overhead light isolating the subject"
    elif emotion == "mystery":
        base = "deep shadows with selective rim lighting, cool blue-teal undertones, silhouette framing"
    elif emotion == "revelation":
        base += ", dramatic shaft of light cutting through darkness, spotlight effect"
    elif emotion == "sorrow":
        base = "desaturated cool light, overcast grey tones, rain-diffused ambient, muted color palette"
    elif emotion == "anger":
        base = "harsh red-orange undertones, aggressive contrast, hard shadows cutting across face"

    if loc_type == "exterior":
        base += ", atmospheric depth haze"

    return base


def _get_shot_type(emotion, is_dialogue, is_narrator, scene_index, subtitle):
    """
    Select shot type using six-agent cinematic expertise.

    FUNDAMENTAL RULE: Characters NEVER look at the camera. Ever.
    In real cinema, actors look at scene partners, objects, into middle distance,
    or off-frame — never at the lens. All framing uses OTS, profile, 3/4 angle,
    environmental, or off-axis compositions.

    Agent perspectives applied:
    - Script Analyst: Story beat determines emphasis (turning points get close-ups)
    - Cinematographer: Lens choice, focal length, depth of field
    - Film Director: Blocking, eyeline, performance framing
    - DoP: Lighting integration with shot type
    - Production Designer: Environmental context and spatial grounding
    - Editor: Coverage variety, cutting rhythm, visual continuity
    """
    sub_lower = subtitle.lower()

    # ── Scene-opening establishing shots (Editor: coverage requires an orient) ──
    if scene_index == 0 and is_narrator:
        return ("wide establishing shot, 24mm lens, deep focus, symmetrical composition, "
                "characters small within the architectural space, environmental storytelling")

    # ── Action-driven shots (Cinematographer: movement demands specific rigs) ──
    if any(kw in sub_lower for kw in ["walked", "strode", "marched", "entered", "left", "drove", "arrived"]):
        return ("steadicam tracking medium shot following from 3/4 rear angle, "
                "35mm lens, fluid movement paralleling the character's stride")
    if any(kw in sub_lower for kw in ["city skyline", "mansion", "estate", "building", "hall", "valley"]):
        return ("sweeping wide-angle establishing shot, 18mm lens, epic scale, "
                "golden ratio composition, atmospheric depth haze")
    if any(kw in sub_lower for kw in ["eyes", "gaze", "stare", "look", "glance", "watched"]):
        return ("extreme close-up on eyes in profile, razor-thin depth of field, "
                "iris detail visible, character gazing off-frame at unseen subject")
    if any(kw in sub_lower for kw in ["hands", "keys", "paper", "certificate", "glass", "ring", "letter"]):
        return ("tight insert close-up of hands and object, 100mm macro lens, "
                "shallow depth of field, texture detail, character's face out of frame")
    if any(kw in sub_lower for kw in ["kiss", "lips", "touch", "embrace"]):
        return ("intimate two-shot from low side angle, 85mm lens, soft focus edges, "
                "characters in profile facing each other, shallow depth of field")

    # ── Emotion-driven shots (all six agents: emotion shapes every department) ──
    shot_map = {
        "power": ("low-angle medium shot from knee height, 28mm wide lens, "
                  "character towering in frame, looking down past camera at someone below, "
                  "strong diagonal composition"),
        "vulnerability": ("high-angle close shot looking down on subject, 50mm lens, "
                          "character curled inward gazing at own hands, compressed framing, "
                          "isolating negative space around them"),
        "tension": ("tight over-the-shoulder shot, 85mm lens, shallow depth of field, "
                    "focused character's 3/4 profile in sharp focus against blurred listener, "
                    "tension in the negative space between them"),
        "romance": ("two-shot from low side angle, 85mm lens with soft background separation, "
                    "characters facing each other in profile, warm intimate framing, "
                    "foreground bokeh from candles or flowers"),
        "shock": ("sudden close-up from off-axis angle, 40mm lens, character's 3/4 profile, "
                  "widened eyes visible, dramatic focal pull from background to face"),
        "anger": ("dynamic low-angle close shot, slight Dutch tilt, 35mm lens, "
                  "character turning sharply, jaw and clenched fist in frame, "
                  "aggressive diagonal composition"),
        "irony": ("medium shot, centered Wes Anderson-style composition, 40mm lens, "
                  "character looking off to the side with subtle smirk, "
                  "deadpan symmetrical framing"),
        "revelation": ("slow dolly-in framing, 50mm lens, rack focus from background object "
                       "to character's dawning expression in 3/4 profile, dramatic depth shift"),
        "mystery": ("silhouette medium shot, backlit with rim light only, 35mm lens, "
                    "character facing away or in deep profile, obscured features, "
                    "noir-inspired shadow play"),
        "sorrow": ("static wide shot, 28mm lens, character small and alone in vast space, "
                   "looking downward or into middle distance away from camera, "
                   "overwhelming negative space conveying isolation"),
        "determination": ("level medium shot, 50mm lens at eye height, strong 3/4 angle, "
                          "character looking past camera into determined middle distance, "
                          "centered power composition"),
    }

    if emotion in shot_map:
        return shot_map[emotion]

    # ── Dialogue default: coverage pattern (Editor: needs variety for cutting) ──
    # NEVER frontal, NEVER looking at camera — real dialogue coverage
    if is_dialogue:
        dialogue_shots = [
            ("over-the-shoulder close-up, 85mm lens, shallow depth of field, "
             "listener's shoulder blurred in foreground, speaker in sharp 3/4 profile"),
            ("clean single medium close-up, 50mm lens, rule of thirds placement, "
             "character looking screen-left at off-frame conversation partner"),
            ("three-quarter profile shot, 65mm lens, Rembrandt lighting triangle on near cheek, "
             "depth layering with practical lights in background"),
            ("medium shot with environmental context, 35mm lens, character grounded in space, "
             "natural eyeline directed at scene partner off-frame"),
            ("low-angle clean single, 40mm lens, character's chin and jawline emphasized, "
             "gazing down at conversational partner, authority framing"),
            ("wide two-shot, 28mm lens, characters separated by architectural element, "
             "both in profile facing each other, tension in the gap between them"),
        ]
        return dialogue_shots[scene_index % len(dialogue_shots)]

    # ── Narrator default: visual variety (Production Designer: world-building) ──
    narrator_shots = [
        ("cinematic medium wide shot, 35mm lens, environmental storytelling, "
         "character observed from distance, atmospheric depth and texture"),
        ("close-up detail shot on hands or object, 100mm lens, texture and emotion, "
         "shallow depth of field, person partially out of frame"),
        ("tracking medium shot from side angle, 50mm lens on steadicam, "
         "fluid parallel movement, character in profile moving through space"),
        ("wide atmospheric shot, 24mm lens, character small against vast setting, "
         "looking away into the environment, epic scale and loneliness"),
        ("high-angle observational shot, 28mm lens looking down, "
         "character unaware of being watched, voyeuristic documentary framing"),
        ("split-diopter composition, foreground object sharp alongside character in background, "
         "both planes in focus, Spielbergian depth storytelling"),
    ]
    return narrator_shots[scene_index % len(narrator_shots)]


def build_prompt(subtitle, character, scene_heading, costume_desc, acd_comment="",
                 scene_index=0):
    """
    Build a deeply cinematic prompt that tells a visual story.

    This is the Cinematographer Agent — it thinks about:
    - Shot type & camera angle (varies per emotion, action, dialogue rhythm)
    - Lighting design (time of day × emotional tone × location)
    - Character physicality (costume, posture, expression)
    - Composition & framing (rule of thirds, negative space, depth)
    - Visual continuity (shot variety within scenes)
    - Atmospheric storytelling (fog, rain, dust, light shafts)
    """
    is_narrator = character.upper() in ("PS", "PS1", "PS2", "") or not character.strip()
    is_dialogue = not is_narrator

    # Detect emotion and parse scene
    emotion = _detect_emotion(subtitle)
    loc_type, location, tod = _parse_scene(scene_heading)
    lighting = _get_lighting(tod, emotion, loc_type)
    shot_type = _get_shot_type(emotion, is_dialogue, is_narrator, scene_index, subtitle)

    # ─── Character description ───
    char_block = ""
    if is_dialogue:
        char_key = character.strip().lower().split()[0] if character.strip() else ""
        char_info = CHARACTER_DB.get(char_key, {})
        physical = char_info.get("desc", "")
        traits = char_info.get("traits", "")

        # Determine expression from emotion
        expressions = {
            "power": "commanding gaze, jaw set with authority",
            "vulnerability": "eyes glistening, guarded fragility",
            "tension": "narrowed eyes, controlled micro-expressions",
            "romance": "softened gaze, parted lips, warmth in eyes",
            "shock": "widened eyes, frozen mid-breath, pupils dilated",
            "anger": "clenched jaw, nostrils flared, barely contained fury",
            "irony": "subtle smirk, one eyebrow raised, amused detachment",
            "revelation": "dawning realization across features, breath caught",
            "mystery": "unreadable expression, shadowed features",
            "sorrow": "downcast eyes, weight of grief visible in posture",
            "determination": "steeled expression, chin lifted, unwavering focus",
            "neutral": "natural resting expression, composed",
        }
        expression = expressions.get(emotion, "natural expression")

        char_block = f"{physical}. {expression}."
        if costume_desc:
            char_block += f" Wearing {costume_desc}."
        if traits and emotion != "neutral":
            char_block += f" Character energy: {traits}."

    # ─── Location & atmosphere ───
    location_block = ""
    if location:
        location_block = f"Location: {location}."
        # Add atmospheric details based on setting type
        if loc_type == "interior":
            if "courthouse" in location.lower():
                location_block += " Institutional marble corridors, harsh fluorescent lighting mixing with window light, formal severity."
            elif "villa" in location.lower() or "sapphire" in location.lower():
                location_block += " Ultra-luxury modern interior, floor-to-ceiling windows, minimalist elegance, expensive materials."
            elif "banquet" in location.lower() or "wedding" in location.lower():
                location_block += " Grand wedding hall, ornate chandeliers, floral arrangements, warm ambient glow."
            elif "study" in location.lower():
                location_block += " Dark wood-paneled study, leather furniture, fireplace glow, old money atmosphere."
            elif "estate" in location.lower() or "parlor" in location.lower():
                location_block += " Old-money mansion interior, antique furnishings, rich textures, inherited wealth."
        elif loc_type == "exterior":
            if "valley" in location.lower():
                location_block += " Lush mountain valley, dramatic cliff-side, pristine nature meeting luxury."

    # ─── ACD direction (creative intent) ───
    acd_block = ""
    if acd_comment and acd_comment.strip():
        acd_block = f"Creative direction: {acd_comment.strip()}."

    # ─── Film Director: performance/blocking direction ───
    # What is the character DOING physically in this moment?
    director_block = ""
    if is_dialogue:
        sub_lower = subtitle.lower()
        if any(kw in sub_lower for kw in ["walked", "strode", "entered", "arrived"]):
            director_block = "Character caught mid-stride, body in motion, weight shifting forward."
        elif any(kw in sub_lower for kw in ["turned", "spun", "whipped"]):
            director_block = "Character mid-turn, body torqued, momentum visible in fabric and hair."
        elif any(kw in sub_lower for kw in ["sat", "seated", "leaned"]):
            director_block = "Character settled in posture, weight grounded, hands occupied."
        elif any(kw in sub_lower for kw in ["stood", "rose", "straightened"]):
            director_block = "Character standing with deliberate posture, spine aligned, shoulders set."
        elif any(kw in sub_lower for kw in ["whisper", "quiet", "softly"]):
            director_block = "Character leaning in close to listener, intimate physical proximity, lowered chin."
        elif emotion == "tension":
            director_block = "Character's body held still with coiled tension, micro-movements only."
        elif emotion == "power":
            director_block = "Character occupying space with expansive body language, chin raised."

    # ─── Assemble the cinematic prompt ───
    parts = [
        f"Ultra-realistic cinematic still frame from a prestige A24 drama. {shot_type}.",
        f"Scene: {subtitle.strip()}",
    ]

    if char_block:
        parts.append(char_block)
    if director_block:
        parts.append(director_block)
    if location_block:
        parts.append(location_block)
    if acd_block:
        parts.append(acd_block)

    parts.append(f"Lighting: {lighting}.")

    # Technical quality tokens — DoP + Cinematographer agent expertise
    # Camera: ARRI ALEXA 35 (A24/prestige drama standard)
    # Lenses: Cooke S4/i primes (warm, organic, skin-flattering)
    # Film stock emulation: Kodak Vision3 500T for night, 250D for day
    film_stock = "Kodak Vision3 500T tungsten" if tod == "night" else "Kodak Vision3 250D daylight"
    parts.append(
        f"Shot on ARRI ALEXA 35 with Cooke S4/i prime lenses, {film_stock} emulation, "
        "2.39:1 anamorphic widescreen, visible pores, subsurface skin scattering, "
        "photorealistic skin texture, organic film grain, cinematic color grading, "
        "shallow depth of field with creamy bokeh. "
        "No text, no words, no letters, no watermark, no one looking at camera."
    )

    prompt = " ".join(parts)
    prompt = re.sub(r'\s+', ' ', prompt).strip()
    return prompt


# ─── Google Workspace helpers ────────────────────────────────────────────────
def gws(cmd_args, stdin_data=None, timeout=90, retries=2):
    cmd = ["uvx", "gws-cli"] + cmd_args
    for attempt in range(retries + 1):
        try:
            r = subprocess.run(cmd, input=stdin_data, capture_output=True,
                               text=True, timeout=timeout)
            result = json.loads(r.stdout)
            time.sleep(0.5)
            return result
        except Exception:
            if attempt < retries:
                time.sleep(3)
                continue
            return {"status": "error", "err": f"Failed after {retries+1} attempts"}


def gws_read(sheet_id, range_str):
    result = gws(["sheets", "read", sheet_id, range_str])
    vals = result.get("values", {})
    if isinstance(vals, dict):
        data = vals.get("data", "")
        if isinstance(data, str):
            try:
                return json.loads(data)
            except Exception:
                return []
        return data
    return vals


def upload_to_drive(filepath, filename):
    """Upload file to Drive, share publicly, return file ID."""
    r = subprocess.run(
        ["uvx", "gws-cli", "drive", "upload", str(filepath),
         "-f", DRIVE_FOLDER_ID, "-n", filename],
        capture_output=True, text=True, timeout=60,
    )
    d = json.loads(r.stdout)
    file_id = d.get("file", {}).get("id", "")
    if file_id:
        subprocess.run(
            ["uvx", "gws-cli", "drive", "share", file_id,
             "--type", "anyone", "--role", "reader"],
            capture_output=True, text=True, timeout=15,
        )
    return file_id


def write_image_to_sheet(row_num, file_id):
    """Write Drive link to column K and =IMAGE() preview to column F."""
    drive_link = f"https://drive.google.com/file/d/{file_id}/view"
    preview = f'=IMAGE("https://drive.google.com/thumbnail?id={file_id}&sz=w200")'
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!K{row_num}", "--stdin"],
        stdin_data=json.dumps([[drive_link]]))
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!F{row_num}", "--stdin"],
        stdin_data=json.dumps([[preview]]))


# ─── Freepik browser automation ──────────────────────────────────────────────
async def dismiss_modals(page):
    for btn_text in ["OK", "Close", "Dismiss", "No thanks", "Not now", "Got it"]:
        try:
            btn = page.locator(f"button:has-text('{btn_text}')").first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(force=True)
                await asyncio.sleep(0.5)
        except:
            pass
    try:
        x_btn = page.locator("[aria-label='Close']").first
        if await x_btn.count() > 0 and await x_btn.is_visible():
            await x_btn.click(force=True)
            await asyncio.sleep(0.3)
    except:
        pass
    for _ in range(3):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)


async def type_prompt(page, prompt_el, text):
    """Clear and type text into the Freepik prompt input."""
    await prompt_el.evaluate("el => { el.innerHTML = ''; el.textContent = ''; }")
    await asyncio.sleep(0.3)
    await prompt_el.click(force=True)
    await asyncio.sleep(0.2)
    current = await prompt_el.evaluate("el => el.textContent")
    if current and current.strip():
        await page.keyboard.press("Meta+a")
        await asyncio.sleep(0.1)
        await page.keyboard.press("Backspace")
        await asyncio.sleep(0.2)
    await page.evaluate("text => navigator.clipboard.writeText(text)", text)
    await page.keyboard.press("Meta+v")
    await asyncio.sleep(1.0)
    entered = await prompt_el.evaluate("el => el.textContent")
    if text[:30] not in (entered or ""):
        await prompt_el.evaluate("el => { el.innerHTML = ''; el.textContent = ''; }")
        await asyncio.sleep(0.2)
        await prompt_el.click(force=True)
        await asyncio.sleep(0.2)
        await page.evaluate("text => navigator.clipboard.writeText(text)", text)
        await page.keyboard.press("Meta+v")
        await asyncio.sleep(1.0)


_current_freepik_char = ""  # tracks which character is currently selected
_current_style_ref = ""     # tracks which location style reference is active


def _current_freepik_char_reset():
    """Reset character tracking for new browser session."""
    global _current_freepik_char, _current_style_ref
    _current_freepik_char = ""
    _current_style_ref = ""


async def _setup_model(page):
    """Select the configured model in Freepik."""
    MODEL_SELECTORS_SLIM = {
        "Cinematic": "ai-model-item-slim-cinematic",
        "Google Nano Banana 2": "ai-model-item-slim-imagen-nano-banana-2-flash",
        "Flux.2 Pro": "ai-model-item-slim-flux-2",
        "Auto": "ai-model-item-slim-auto",
    }
    MODEL_SELECTORS_FULL = {
        "Google Nano Banana Pro": "ai-model-item-imagen-nano-banana-2",
        "Google Nano Banana": "ai-model-item-imagen-nano-banana",
        "Google Nano Banana 2": "ai-model-item-imagen-nano-banana-2-flash",
        "Cinematic": "ai-model-item-cinematic",
        "Flux.2 Pro": "ai-model-item-flux-2",
        "Auto": "ai-model-item-auto",
    }

    print(f"Selecting model: {MODEL}...")
    model_trigger = page.locator("[data-cy='tti-mode-selector-v3-trigger']")
    if await model_trigger.count() == 0:
        print("  WARNING: Model trigger not found")
        return
    current_model = (await model_trigger.inner_text()).strip()
    print(f"  Current model: {current_model}")

    if MODEL in current_model:
        print(f"  Already on {MODEL}")
        return

    await model_trigger.click()
    await asyncio.sleep(2)

    selected = False
    slim_cy = MODEL_SELECTORS_SLIM.get(MODEL, "")
    if slim_cy:
        btn = page.locator(f"[data-cy='{slim_cy}']")
        if await btn.count() > 0:
            await btn.click()
            await asyncio.sleep(2)
            print(f"  OK: Selected {MODEL}")
            selected = True

    if not selected:
        all_btn = page.locator("[data-cy='ai-model-selector-show-all-button']")
        if await all_btn.count() > 0:
            await all_btn.click()
            await asyncio.sleep(2)
        full_cy = MODEL_SELECTORS_FULL.get(MODEL, "")
        if full_cy:
            btn = page.locator(f"[data-cy='{full_cy}']")
            if await btn.count() > 0:
                await btn.click()
                await asyncio.sleep(2)
                print(f"  OK: Selected {MODEL} (from all models)")
                selected = True

    if not selected:
        target = page.locator(f"text='{MODEL}'").first
        if await target.count() > 0:
            await target.click()
            await asyncio.sleep(2)
            print(f"  OK: Selected {MODEL} (text match)")
        else:
            print(f"  WARNING: Could not find {MODEL}")
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.5)


async def _setup_aspect_ratio(page):
    """Select the configured aspect ratio."""
    ASPECT_RATIO = CONFIG.get("aspect_ratio", "16:9")
    print(f"Setting aspect ratio: {ASPECT_RATIO}...")
    ar_btn = page.locator("[data-cy='image-aspect-ratio-input']")
    if await ar_btn.count() == 0:
        return
    current_ar = (await ar_btn.inner_text()).strip()
    if ASPECT_RATIO in current_ar:
        print(f"  Already on {ASPECT_RATIO}")
        return
    await ar_btn.click()
    await asyncio.sleep(1.5)
    ar_option = page.locator(f"[data-cy='popover-option']:has-text('{ASPECT_RATIO}')")
    if await ar_option.count() > 0:
        await ar_option.first.click()
        await asyncio.sleep(1)
        print(f"  OK: Set to {ASPECT_RATIO}")
    else:
        print(f"  WARNING: Could not find {ASPECT_RATIO} option")
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.5)


async def _setup_resolution(page):
    """Select the configured resolution."""
    RESOLUTION = CONFIG.get("resolution", "2K")
    print(f"Setting resolution: {RESOLUTION}...")
    res_btn = page.locator("[data-cy='image-resolution-input']")
    if await res_btn.count() == 0:
        return
    current_res = (await res_btn.inner_text()).strip()
    if RESOLUTION in current_res:
        print(f"  Already on {RESOLUTION}")
        return
    await res_btn.click()
    await asyncio.sleep(1.5)
    res_option = page.locator(f"[data-cy='popover-option']:has-text('{RESOLUTION}')")
    if await res_option.count() > 0:
        await res_option.first.click()
        await asyncio.sleep(1)
        print(f"  OK: Set to {RESOLUTION}")
    else:
        print(f"  WARNING: Could not find {RESOLUTION} option")
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.5)


async def upload_style_reference(page, local_image_path):
    """Upload a location reference image as a Style reference in Freepik.
    Skips if the same reference is already active.

    Flow: click Style placeholder → Uploads tab → set file input → wait for upload → select it.
    """
    global _current_style_ref
    path_str = str(local_image_path)

    if path_str == _current_style_ref:
        print("    Style ref already active")
        return True

    try:
        # Step 1: Click Style placeholder to open reference panel
        style_btn = page.locator("[data-cy='reference-style-placeholder']")
        if await style_btn.count() == 0:
            print("    WARNING: Style placeholder not found")
            return False
        await style_btn.click(force=True)
        await asyncio.sleep(2)

        # Step 2: Click "Uploads" tab in the sidebar
        uploads_tab = page.locator("[data-cy='reference-sidebar-upload']")
        if await uploads_tab.count() > 0:
            await uploads_tab.click(force=True)
            await asyncio.sleep(1.5)

        # Step 3: Set file on the hidden file input
        file_input = page.locator("[data-cy='advanced-selection-upload-file-input']")
        if await file_input.count() > 0:
            await file_input.set_input_files(path_str)
            await asyncio.sleep(3)  # wait for upload to process
        else:
            print("    WARNING: File input not found")
            await _dismiss_reference_modal(page)
            return False

        # Step 4: Click the first (most recent) uploaded image to select it
        # After upload, the image appears as a selectable item in the uploads grid
        await asyncio.sleep(2)
        # Try clicking the first image in the uploads grid
        upload_items = page.locator("[data-cy='reference-sidebar-upload'] ~ div img, [data-cy='advanced-selection-modal'] img").first
        if await upload_items.count() > 0:
            await upload_items.click(force=True)
            await asyncio.sleep(1.5)
        else:
            # Try any clickable image in the modal
            any_img = page.locator("[data-cy='advanced-selection-modal'] [role='button'], [data-cy='advanced-selection-modal'] button").first
            if await any_img.count() > 0:
                await any_img.click(force=True)
                await asyncio.sleep(1.5)

        # Step 5: Dismiss the modal
        await _dismiss_reference_modal(page)

        _current_style_ref = path_str
        print(f"    Style ref uploaded: {Path(path_str).name}")
        return True

    except Exception as e:
        print(f"    WARNING: Style ref upload failed: {e}")
        try:
            await _dismiss_reference_modal(page)
        except:
            pass
        return False


async def remove_style_reference(page):
    """Remove the current style reference if any."""
    global _current_style_ref
    if not _current_style_ref:
        return
    try:
        # Look for remove button near the style reference
        style_area = page.locator("[data-cy='reference-style-placeholder']")
        if await style_area.count() > 0:
            # Check if there's a remove/X button
            remove_btn = style_area.locator("[aria-label='Remove'], [aria-label='Delete'], button:has-text('×')").first
            if await remove_btn.count() > 0:
                await remove_btn.click(force=True)
                await asyncio.sleep(0.5)
                _current_style_ref = ""
    except:
        pass


async def _dismiss_reference_modal(page):
    """Close the reference selection modal."""
    modal = page.locator("[data-cy='advanced-selection-modal']")
    if await modal.count() > 0 and await modal.is_visible():
        close_btn = modal.locator("[aria-label='Close'], button:has-text('×')").first
        if await close_btn.count() > 0:
            await close_btn.click(force=True)
            await asyncio.sleep(0.5)
        else:
            await page.mouse.click(10, 10)
            await asyncio.sleep(0.5)
    for _ in range(3):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)


async def _dismiss_character_modal(page):
    """Force-close the character selection modal if it's open."""
    # Check for the modal overlay
    modal = page.locator("[data-cy='advanced-selection-modal']")
    if await modal.count() > 0 and await modal.is_visible():
        # Try clicking the X / close button inside the modal
        close_btn = modal.locator("[aria-label='Close'], button:has-text('×')").first
        if await close_btn.count() > 0:
            await close_btn.click(force=True)
            await asyncio.sleep(0.5)
        else:
            # Click outside the modal to dismiss
            await page.mouse.click(10, 10)
            await asyncio.sleep(0.5)
    # Escape a few times as fallback
    for _ in range(3):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)
    # Verify modal is gone
    if await modal.count() > 0 and await modal.is_visible():
        await page.mouse.click(10, 10)
        await asyncio.sleep(0.5)


async def select_character(page, character_label):
    """
    Select a character from Freepik's "My Characters" panel.
    Uses FREEPIK_NAME_MAP to convert sheet labels to Freepik names.
    Skips re-selection if the same character is already active.

    Returns True if character was selected (or already active).
    """
    global _current_freepik_char
    freepik_name = get_freepik_name(character_label)
    if not freepik_name:
        return False

    # Skip if same character already selected
    if freepik_name == _current_freepik_char:
        print(f"    @{freepik_name} already active")
        return True

    try:
        # Dismiss any lingering modal first
        await _dismiss_character_modal(page)
        await asyncio.sleep(0.5)

        # Step 1: Open Character panel — use the small sidebar button
        # The sidebar "Character" button has class "text-2xs"
        char_btn = page.locator("span.text-2xs:text-is('Character')").first
        if await char_btn.count() == 0:
            char_btn = page.get_by_text("Character", exact=True).first
        if await char_btn.count() > 0:
            await char_btn.click(force=True)
            await asyncio.sleep(2)
        else:
            print(f"    WARNING: 'Character' button not found")
            return False

        # Step 2: Click "My Characters" tab
        my_chars_tab = page.get_by_text("My Characters", exact=True).first
        if await my_chars_tab.count() > 0:
            await my_chars_tab.click(force=True)
            await asyncio.sleep(1.5)
        else:
            print(f"    WARNING: 'My Characters' tab not found")
            await _dismiss_character_modal(page)
            return False

        # Step 3: Find and click the character by @Name label
        char_el = page.locator(f"text='@{freepik_name}'").first
        if await char_el.count() == 0:
            # Try without exact match
            char_el = page.locator(f"text=@{freepik_name}").first

        if await char_el.count() > 0:
            await char_el.click(force=True)
            await asyncio.sleep(1.5)
            _current_freepik_char = freepik_name
            print(f"    Selected character: @{freepik_name} (from '{character_label}')")
        else:
            print(f"    WARNING: @{freepik_name} not found in My Characters")

        # Step 4: Dismiss the modal
        await _dismiss_character_modal(page)
        return freepik_name == _current_freepik_char

    except Exception as e:
        print(f"    WARNING: Character selection failed: {e}")
        try:
            await _dismiss_character_modal(page)
        except:
            pass
        return False


async def deselect_character(page):
    """Remove any currently selected character reference."""
    global _current_freepik_char
    try:
        # Look for remove/deselect buttons near the active character reference
        for selector in ["[aria-label='Remove']", "[aria-label='Delete']",
                         "button:has-text('Remove')"]:
            btns = page.locator(selector)
            count = await btns.count()
            if count > 0:
                await btns.first.click(force=True)
                await asyncio.sleep(0.5)
                _current_freepik_char = ""
                return
    except:
        pass


async def wait_for_generation(page, min_wait=25, max_wait=300):
    """Hybrid wait: fixed minimum + API polling."""
    for second in range(min_wait):
        await asyncio.sleep(1)
        if second % 5 == 4:
            try:
                page_text = await page.inner_text("body")
                if "Moderated" in page_text or "Image blocked" in page_text:
                    print("    MODERATED — dismissing")
                    for btn_text in ["Delete", "Retry"]:
                        btn = page.locator(f"button:has-text('{btn_text}')").first
                        if await btn.count() > 0:
                            await btn.click(force=True)
                            await asyncio.sleep(1)
                            break
                    return "moderated"
            except:
                pass

    # API polling
    api_works = False
    try:
        response = await page.request.get(HISTORY_API.format(page=1))
        data = json.loads(await response.text())
        baseline_count = len(data.get("data", []))
        if baseline_count > 0:
            api_works = True
    except:
        pass

    if not api_works:
        await asyncio.sleep(5)
        return "ok"

    try:
        response = await page.request.get(HISTORY_API.format(page=1))
        data = json.loads(await response.text())
        items = data.get("data", [])
        if items:
            from datetime import datetime, timezone
            newest = items[0].get("creation", {}).get("created_at", "")
            if newest:
                created = datetime.fromisoformat(newest.replace("+00:00", "+00:00"))
                age = (datetime.now(timezone.utc) - created).total_seconds()
                if age < min_wait + 10:
                    return "ok"
    except:
        return "ok"

    waited = min_wait
    poll_interval = 15
    snapshot_count = baseline_count

    while waited < max_wait:
        await asyncio.sleep(poll_interval)
        waited += poll_interval

        try:
            page_text = await page.inner_text("body")
            if "Moderated" in page_text or "Image blocked" in page_text:
                print("    MODERATED — dismissing")
                for btn_text in ["Delete", "Retry"]:
                    btn = page.locator(f"button:has-text('{btn_text}')").first
                    if await btn.count() > 0:
                        await btn.click(force=True)
                        await asyncio.sleep(1)
                        break
                return "moderated"
        except:
            pass

        try:
            response = await page.request.get(HISTORY_API.format(page=1))
            data = json.loads(await response.text())
            count_now = len(data.get("data", []))
            if count_now > snapshot_count:
                return "ok"
        except:
            pass

        if waited % 30 == 0:
            print(f"    ... {waited}s (waiting for generation)")

    return "timeout"


def _download_via_python(url, filepath):
    """Fallback: download via Python urllib when browser CDN DNS fails."""
    import urllib.request
    import ssl
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    })
    try:
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
            data = resp.read()
            filepath.write_bytes(data)
            return len(data)
    except Exception:
        return 0


async def _download_via_js_fetch(page, url, filepath):
    """Fallback: download via in-page JavaScript fetch (bypasses Playwright request layer)."""
    try:
        b64_data = await page.evaluate("""
            async (url) => {
                const resp = await fetch(url);
                const blob = await resp.blob();
                const reader = new FileReader();
                return new Promise((resolve, reject) => {
                    reader.onload = () => resolve(reader.result.split(',')[1]);
                    reader.onerror = reject;
                    reader.readAsDataURL(blob);
                });
            }
        """, url)
        import base64
        data = base64.b64decode(b64_data)
        filepath.write_bytes(data)
        return len(data)
    except Exception:
        return 0


async def download_from_api(page, gen_queue, gen_results):
    """Download generated images via Freepik API, matched by prompt text.
    Uses three download strategies: browser request → JS fetch → Python urllib."""
    await page.goto(HISTORY_URL, timeout=90000, wait_until="domcontentloaded")
    await asyncio.sleep(5)
    await dismiss_modals(page)

    all_api_items = []
    for pg in range(1, 6):  # up to 250 items
        try:
            response = await page.request.get(HISTORY_API.format(page=pg))
            data = json.loads(await response.text())
            items = data.get("data", [])
            all_api_items.extend(items)
            if len(items) < 50:
                break
        except:
            break
    print(f"  Fetched {len(all_api_items)} items from API")

    def norm(s):
        return " ".join(s.lower().split())

    downloads = {}
    successful_ids = [sid for sid, r in gen_results.items() if r == "ok"]

    for shot_id in successful_ids:
        item_data = next((p for p in gen_queue if p["id"] == shot_id), None)
        if not item_data:
            continue

        softened_norm = norm(soften_prompt(item_data["prompt"]))
        original_norm = norm(item_data["prompt"])

        for api_item in all_api_items:
            name = api_item.get("name", "")
            download_url = api_item.get("download_url", "")
            if not name or not download_url:
                continue

            name_norm = norm(name)
            if (name_norm[:150] == softened_norm[:150] or
                name_norm[:150] == original_norm[:150]):
                filepath = IMAGES_DIR / f"{shot_id}.png"
                size = 0

                # Strategy 1: Playwright browser request
                try:
                    resp = await page.request.get(download_url)
                    body = await resp.body()
                    filepath.write_bytes(body)
                    size = len(body)
                except Exception as e1:
                    print(f"  Browser download failed ({e1}), trying JS fetch...")
                    # Strategy 2: In-page JavaScript fetch
                    size = await _download_via_js_fetch(page, download_url, filepath)
                    if size == 0:
                        print(f"  JS fetch failed, trying Python urllib...")
                        # Strategy 3: Python urllib (bypasses browser entirely)
                        size = _download_via_python(download_url, filepath)

                if size > 0:
                    print(f"  Downloaded {shot_id}: {size / 1024:.0f} KB")
                    downloads[shot_id] = {"filepath": filepath, "download_url": download_url}
                else:
                    print(f"  ALL download methods failed for {shot_id}")
                break

    return downloads


# ─── Sheet scanning ──────────────────────────────────────────────────────────
def get_rows_to_generate(start_row, end_row):
    """
    Read rows from the sheet and build generation queue.
    Only includes rows where column K (Image Link 1) is empty.

    Columns: A=timestamp, B=scene heading, C=character, D=subtitle,
             E=ACD comments, K=image link 1

    Tracks scene_index for shot variety within each scene.
    """
    rows = gws_read(TARGET_SHEET, f"'{TARGET_TAB}'!A{start_row}:M{end_row}")
    if not rows:
        print("ERROR: Could not read sheet data")
        return []

    gen_queue = []
    current_scene_heading = ""
    scene_index = 0  # shot counter within current scene

    for i, row in enumerate(rows):
        actual_row = start_row + i  # 1-indexed sheet row

        # Extract columns
        scene_heading = row[1].strip() if len(row) > 1 else ""
        character = row[2].strip() if len(row) > 2 else ""
        subtitle = row[3].strip() if len(row) > 3 else ""
        acd_comment = row[4].strip() if len(row) > 4 else ""

        # Track current scene heading — reset shot counter on scene change
        if scene_heading and scene_heading != current_scene_heading:
            current_scene_heading = scene_heading
            scene_index = 0

        # Check if image already exists (col K = index 10)
        has_image = len(row) > 10 and row[10].strip()
        if has_image:
            scene_index += 1
            continue

        # Skip empty subtitle rows
        if not subtitle:
            continue

        # Build prompt with cinematic intelligence
        costume = get_costume(character, current_scene_heading)
        freepik_name = get_freepik_name(character)
        loc_url, loc_heading = get_location_ref(current_scene_heading)
        prompt = build_prompt(
            subtitle, character, current_scene_heading, costume,
            acd_comment, scene_index=scene_index,
        )

        shot_id = f"sb_row{actual_row}"

        gen_queue.append({
            "id": shot_id,
            "row": actual_row,
            "character": character,
            "freepik_name": freepik_name,
            "subtitle": subtitle[:60],
            "scene": current_scene_heading[:50],
            "scene_full": current_scene_heading,
            "prompt": prompt,
            "location_ref_url": loc_url,
            "costume": costume[:80] if costume else "",
        })

        scene_index += 1

    return gen_queue


# ─── Main pipeline ───────────────────────────────────────────────────────────
async def run(start_row, end_row, dry_run=False, use_refs=True):
    """Main generation pipeline."""
    global _current_freepik_char, _current_style_ref
    _current_freepik_char = ""
    _current_style_ref = ""
    load_costumes()
    load_locations()

    print(f"\n{'='*60}")
    print(f"SIGNED & BOUND — Image Generation")
    print(f"Sheet: {TARGET_TAB}")
    print(f"Rows: {start_row} → {end_row}")
    print(f"References: {'ON' if use_refs else 'OFF'}")
    print(f"{'='*60}")

    gen_queue = get_rows_to_generate(start_row, end_row)
    print(f"\n{len(gen_queue)} rows need images")

    if not gen_queue:
        print("Nothing to generate!")
        return

    # Pre-download location reference images
    loc_urls_seen = set()
    for item in gen_queue:
        loc_url = item.get("location_ref_url", "")
        if loc_url and loc_url not in loc_urls_seen:
            loc_urls_seen.add(loc_url)
            download_location_image(loc_url)
    if loc_urls_seen:
        print(f"Cached {len(loc_urls_seen)} unique location reference images")

    # Show preview
    for item in gen_queue[:8]:
        fpk = item.get("freepik_name", "")
        char_label = item["character"] or "NARRATOR"
        ref_info = f" → @{fpk}" if fpk else " (no ref)"
        loc_info = " [LOC REF]" if item.get("location_ref_url") else ""
        costume_info = f" | Costume: {item['costume']}" if item.get("costume") else ""
        print(f"\n  Row {item['row']} [{char_label}{ref_info}]{loc_info}")
        print(f"    Subtitle: {item['subtitle']}")
        print(f"    Prompt: {item['prompt'][:150]}...")
        if costume_info:
            print(f"    {costume_info}")
        if item.get("location_ref_url"):
            print(f"    Location ref: {item['location_ref_url'][:80]}...")

    if len(gen_queue) > 8:
        print(f"\n  ... and {len(gen_queue) - 8} more rows")

    if dry_run:
        print(f"\n[DRY RUN] Would generate {len(gen_queue)} images. Run without --dry-run to proceed.")
        return

    # ── Browser session with auto-restart on crash ──
    from playwright.async_api import async_playwright

    BATCH_SIZE = 50  # restart browser every N images to prevent memory/crash issues
    all_gen_results = {}
    all_downloads = {}
    total_queue = len(gen_queue)
    cursor = 0  # current position in gen_queue
    session_num = 0

    while cursor < total_queue:
        session_num += 1
        batch_end = min(cursor + BATCH_SIZE, total_queue)
        batch = gen_queue[cursor:batch_end]
        print(f"\n{'─'*60}")
        print(f"SESSION {session_num}: images {cursor+1}–{batch_end} of {total_queue}")
        print(f"{'─'*60}")

        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=PROFILE_DIR, headless=False, executable_path=BRAVE_PATH,
                    viewport={"width": 1440, "height": 900}, accept_downloads=True,
                    timeout=300000,
                    args=["--disable-blink-features=AutomationControlled",
                          "--disable-session-crashed-bubble", "--disable-infobars"],
                )
                page = context.pages[0] if context.pages else await context.new_page()
                await context.grant_permissions(["clipboard-read", "clipboard-write"])

                print("\nLoading Freepik generator...")
                await page.goto(GENERATOR_URL, timeout=90000, wait_until="domcontentloaded")
                await asyncio.sleep(5)
                await dismiss_modals(page)

                # ── Select model ──
                await _setup_model(page)
                await _setup_aspect_ratio(page)
                await _setup_resolution(page)
                await asyncio.sleep(1)

                # ── Generate batch ──
                current_location_url = ""
                _current_freepik_char_reset()

                for batch_idx, item in enumerate(batch):
                    global_idx = cursor + batch_idx
                    shot_id = item["id"]
                    prompt = soften_prompt(item["prompt"])
                    print(f"\n[{global_idx+1}/{total_queue}] Row {item['row']} [{item['character'] or 'NAR'}]")
                    print(f"  {item['subtitle']}")
                    print(f"  Prompt: {prompt[:100]}...")

                    # ── Location style reference ──
                    if use_refs:
                        loc_url = item.get("location_ref_url", "")
                        if loc_url and loc_url != current_location_url:
                            local_path = download_location_image(loc_url)
                            if local_path:
                                await upload_style_reference(page, local_path)
                                current_location_url = loc_url
                        elif not loc_url and current_location_url:
                            await remove_style_reference(page)
                            current_location_url = ""

                    # ── Character reference ──
                    if use_refs:
                        fpk_name = item.get("freepik_name", "")
                        if fpk_name:
                            await select_character(page, item["character"])
                        elif _current_freepik_char:
                            await deselect_character(page)

                    # Find prompt input
                    prompt_el = None
                    for selector in ["[contenteditable='true']", "textarea", "[role='textbox']"]:
                        el = page.locator(selector)
                        if await el.count() > 0:
                            prompt_el = el.first
                            break

                    if not prompt_el:
                        print("  ERROR: No prompt input found")
                        all_gen_results[shot_id] = "error"
                        continue

                    await type_prompt(page, prompt_el, prompt)

                    # Click Generate
                    gen_btn = page.locator("button:has-text('Generate')").first
                    if await gen_btn.count() > 0:
                        await gen_btn.click(force=True)
                        print(f"  Generate clicked")
                    else:
                        print("  ERROR: No Generate button")
                        all_gen_results[shot_id] = "error"
                        continue

                    result = await wait_for_generation(page)
                    all_gen_results[shot_id] = result
                    if result == "ok":
                        print(f"  GENERATED OK")
                    elif result == "moderated":
                        print(f"  MODERATED — skipped")
                    else:
                        print(f"  TIMEOUT — skipped")

                # ── Batch download ──
                batch_generated = sum(1 for item in batch if all_gen_results.get(item["id"]) == "ok")
                if batch_generated > 0:
                    print(f"\nDownloading {batch_generated} images from API...")
                    batch_downloads = await download_from_api(page, batch, all_gen_results)
                    all_downloads.update(batch_downloads)
                    print(f"  Downloaded: {len(batch_downloads)}")

                await context.close()

            # Batch completed successfully — advance cursor
            cursor = batch_end
            print(f"\nSession {session_num} complete: {batch_end}/{total_queue} done")

        except Exception as e:
            print(f"\n{'!'*60}")
            print(f"SESSION {session_num} CRASHED: {e}")
            print(f"Restarting from image {cursor+1}...")
            print(f"{'!'*60}")
            # Kill any lingering browser processes
            import subprocess as _sp
            _sp.run(["pkill", "-f", "Brave Browser.*--user-data-dir"], capture_output=True)
            await asyncio.sleep(5)
            # Don't advance cursor — retry the same batch
            continue

    # ── Final summary ──
    generated = sum(1 for r in all_gen_results.values() if r == "ok")
    moderated = sum(1 for r in all_gen_results.values() if r == "moderated")
    failed = sum(1 for r in all_gen_results.values() if r not in ("ok", "moderated"))

    print(f"\n{'='*60}")
    print(f"ALL SESSIONS COMPLETE")
    print(f"  Generated: {generated}")
    print(f"  Moderated: {moderated}")
    print(f"  Failed/Timeout: {failed}")
    print(f"  Downloaded: {len(all_downloads)}")
    print(f"{'='*60}")

    downloads = all_downloads

    # Upload to Drive and update sheet
    if downloads:
        print(f"\n{'='*60}")
        print(f"UPLOADING {len(downloads)} IMAGES TO DRIVE")
        print(f"{'='*60}")

        for shot_id, dl_info in sorted(downloads.items()):
            filepath = dl_info["filepath"]
            filename = f"sb_{shot_id}.png"

            print(f"  Uploading {filename}...", end=" ", flush=True)
            file_id = upload_to_drive(filepath, filename)
            if not file_id:
                print("ERROR")
                continue
            print(f"OK ({file_id[:12]}...)")

            queue_item = next((q for q in gen_queue if q["id"] == shot_id), None)
            if queue_item:
                write_image_to_sheet(queue_item["row"], file_id)
                print(f"    -> Row {queue_item['row']}: sheet updated")

            time.sleep(0.5)

    # Final summary
    print(f"\n{'='*60}")
    print(f"ALL DONE")
    print(f"  Rows processed: {len(gen_queue)}")
    print(f"  Generated: {generated}")
    print(f"  Downloaded: {len(downloads)}")
    print(f"  Sheet cells updated: {len(downloads)}")
    print(f"{'='*60}")


def get_rework_rows_to_generate(rework_rows):
    """Build generation queue for specific rework rows only."""
    # Read the full range covering all rework rows
    min_row = min(rework_rows)
    max_row = max(rework_rows)
    rows = gws_read(TARGET_SHEET, f"'{TARGET_TAB}'!A{min_row}:M{max_row}")
    if not rows:
        print("ERROR: Could not read sheet data")
        return []

    gen_queue = []
    current_scene_heading = ""
    scene_index = 0

    for i, row in enumerate(rows):
        actual_row = min_row + i
        scene_heading = row[1].strip() if len(row) > 1 else ""
        character = row[2].strip() if len(row) > 2 else ""
        subtitle = row[3].strip() if len(row) > 3 else ""
        acd_comment = row[4].strip() if len(row) > 4 else ""

        if scene_heading and scene_heading != current_scene_heading:
            current_scene_heading = scene_heading
            scene_index = 0

        if not subtitle:
            continue

        if actual_row not in rework_rows:
            scene_index += 1
            continue

        # Build prompt with rework modifications
        costume = get_costume(character, current_scene_heading)
        freepik_name = get_freepik_name(character)
        loc_url, loc_heading = get_location_ref(current_scene_heading)
        prompt = build_rework_prompt(
            subtitle, character, current_scene_heading, costume,
            acd_comment, scene_index=scene_index,
            rework_reason=rework_rows[actual_row],
        )

        shot_id = f"rw_row{actual_row}"
        gen_queue.append({
            "id": shot_id,
            "row": actual_row,
            "character": character,
            "freepik_name": freepik_name,
            "subtitle": subtitle[:60],
            "scene": current_scene_heading[:50],
            "scene_full": current_scene_heading,
            "prompt": prompt,
            "location_ref_url": loc_url,
            "costume": costume[:80] if costume else "",
        })
        scene_index += 1

    return gen_queue


def build_rework_prompt(subtitle, character, scene_heading, costume_desc,
                        acd_comment="", scene_index=0, rework_reason=""):
    """Build a rework prompt that forces wider framing and avoids previous issues."""
    # Use the base prompt builder
    base_prompt = build_prompt(subtitle, character, scene_heading, costume_desc,
                               acd_comment, scene_index=scene_index)

    # Apply rework-specific overrides
    if "close-up" in rework_reason.lower():
        # Replace any close-up shot type with medium/wide
        base_prompt = re.sub(
            r'(close-up|closeup|macro|tight shot)[^.]*\.',
            'medium wide shot, 35mm lens, full upper body visible with environmental context, '
            'character framed from waist up with generous headroom and breathing space.',
            base_prompt, flags=re.IGNORECASE
        )
        base_prompt += " IMPORTANT: Medium or wide shot only. Show full upper body, waist to head with space above. Never crop tighter than chest-up. Leave room to crop square and vertical."

    if "split" in rework_reason.lower():
        base_prompt += " CRITICAL: Single continuous scene only. One unified frame, one camera angle, one moment in time. No split frames, no panels, no collage, no side-by-side compositions, no diptych."

    if "text" in rework_reason.lower():
        base_prompt += " ABSOLUTE RULE: Zero text, zero words, zero letters, zero numbers, zero writing, zero signage, zero labels anywhere in the image. No readable content on any surface, clothing, paper, or object."

    prompt = re.sub(r'\s+', ' ', base_prompt).strip()
    return prompt


def write_rework_to_sheet(row_num, file_id):
    """Write rework to Column M (Image Link 3) and Column H (Preview 3)."""
    drive_link = f"https://drive.google.com/file/d/{file_id}/view"
    preview = f'=IMAGE("https://drive.google.com/thumbnail?id={file_id}&sz=w200")'
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!M{row_num}", "--stdin"],
        stdin_data=json.dumps([[drive_link]]))
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!H{row_num}", "--stdin"],
        stdin_data=json.dumps([[preview]]))


async def run_reworks(rework_rows, dry_run=False, use_refs=True):
    """Run rework generation for specific rows."""
    global _current_freepik_char, _current_style_ref
    _current_freepik_char = ""
    _current_style_ref = ""
    load_costumes()
    load_locations()

    print(f"\n{'='*60}")
    print(f"SIGNED & BOUND — REWORK Generation")
    print(f"Rows to rework: {len(rework_rows)}")
    print(f"{'='*60}")

    gen_queue = get_rework_rows_to_generate(rework_rows)
    print(f"Queue: {len(gen_queue)} images to regenerate")

    if not gen_queue:
        print("Nothing to rework.")
        return

    if dry_run:
        for item in gen_queue:
            print(f"  Row {item['row']}: {item['subtitle']}")
            print(f"    Prompt: {item['prompt'][:120]}...")
        return

    # Use same batch-based browser session approach
    from playwright.async_api import async_playwright

    BATCH_SIZE = 50
    all_gen_results = {}
    all_downloads = {}
    total_queue = len(gen_queue)
    cursor = 0
    session_num = 0

    # Pre-download location references
    unique_locs = {q["location_ref_url"] for q in gen_queue if q.get("location_ref_url")}
    if unique_locs:
        print(f"\nPre-downloading {len(unique_locs)} location references...")
        for url in unique_locs:
            download_location_image(url)

    while cursor < total_queue:
        session_num += 1
        batch_end = min(cursor + BATCH_SIZE, total_queue)
        batch = gen_queue[cursor:batch_end]
        print(f"\n{'─'*60}")
        print(f"REWORK SESSION {session_num}: images {cursor+1}–{batch_end} of {total_queue}")
        print(f"{'─'*60}")

        try:
            async with async_playwright() as p:
                context = await p.chromium.launch_persistent_context(
                    user_data_dir=PROFILE_DIR, headless=False, executable_path=BRAVE_PATH,
                    viewport={"width": 1440, "height": 900}, accept_downloads=True,
                    timeout=300000,
                    args=["--disable-blink-features=AutomationControlled",
                          "--disable-session-crashed-bubble", "--disable-infobars"],
                )
                page = context.pages[0] if context.pages else await context.new_page()
                await context.grant_permissions(["clipboard-read", "clipboard-write"])

                print("\nLoading Freepik generator...")
                await page.goto(GENERATOR_URL, timeout=90000, wait_until="domcontentloaded")
                await asyncio.sleep(5)
                await dismiss_modals(page)

                await _setup_model(page)
                await _setup_aspect_ratio(page)
                await _setup_resolution(page)
                await asyncio.sleep(1)

                current_location_url = ""
                _current_freepik_char_reset()

                for batch_idx, item in enumerate(batch):
                    global_idx = cursor + batch_idx
                    shot_id = item["id"]
                    prompt = soften_prompt(item["prompt"])
                    print(f"\n[{global_idx+1}/{total_queue}] Row {item['row']} [{item['character'] or 'NAR'}] REWORK")
                    print(f"  {item['subtitle']}")
                    print(f"  Prompt: {prompt[:100]}...")

                    if use_refs:
                        loc_url = item.get("location_ref_url", "")
                        if loc_url and loc_url != current_location_url:
                            local_path = download_location_image(loc_url)
                            if local_path:
                                await upload_style_reference(page, local_path)
                                current_location_url = loc_url
                        elif not loc_url and current_location_url:
                            await remove_style_reference(page)
                            current_location_url = ""

                    if use_refs:
                        fpk_name = item.get("freepik_name", "")
                        if fpk_name:
                            await select_character(page, item["character"])
                        elif _current_freepik_char:
                            await deselect_character(page)

                    prompt_el = None
                    for selector in ["[contenteditable='true']", "textarea", "[role='textbox']"]:
                        el = page.locator(selector)
                        if await el.count() > 0:
                            prompt_el = el.first
                            break

                    if not prompt_el:
                        print("  ERROR: Could not find prompt input!")
                        continue

                    await prompt_el.click()
                    await page.keyboard.press("Meta+a")
                    await asyncio.sleep(0.2)
                    await page.keyboard.press("Backspace")
                    await asyncio.sleep(0.3)
                    await prompt_el.fill(prompt)
                    await asyncio.sleep(0.5)

                    gen_btn = page.locator("[data-cy='tti-generate-button']")
                    if await gen_btn.count() == 0:
                        gen_btn = page.locator("button:has-text('Generate')").first
                    await gen_btn.click()
                    print("  Generating...", end=" ", flush=True)

                    try:
                        await page.wait_for_selector(
                            "[data-cy='pikaso-canvas-image'], img[class*='generated'], img[class*='result']",
                            timeout=180000, state="visible"
                        )
                        await asyncio.sleep(3)
                        print("GENERATED OK")
                        all_gen_results[shot_id] = {"row": item["row"]}
                    except Exception as e:
                        print(f"TIMEOUT/ERROR: {e}")
                        await asyncio.sleep(2)

                    scene_moderation = page.locator("[data-cy*='moderat'], [class*='moderat'], [class*='blocked']")
                    if await scene_moderation.count() > 0:
                        print("  ⚠ Content may have been moderated")

                    await asyncio.sleep(2)

                # Download from history
                print(f"\nDownloading rework batch from history...")
                downloads = await download_from_api(page, context, batch)
                all_downloads.update(downloads)
                print(f"  Downloaded {len(downloads)} rework images")

                cursor = batch_end
                await context.close()

        except Exception as e:
            print(f"\nSession {session_num} error: {e}")
            cursor = batch_end
            try:
                subprocess.run(["pkill", "-f", "Brave.*freepik_profile"], timeout=10)
            except:
                pass
            await asyncio.sleep(5)

    # Upload reworks to Drive and update sheet (columns M and H)
    rework_dir = Path("rework_images")
    rework_dir.mkdir(exist_ok=True)

    if all_downloads:
        print(f"\n{'='*60}")
        print(f"UPLOADING {len(all_downloads)} REWORK IMAGES TO DRIVE")
        print(f"{'='*60}")

        for shot_id, dl_info in sorted(all_downloads.items()):
            filepath = dl_info["filepath"]
            filename = f"{shot_id}.png"

            print(f"  Uploading {filename}...", end=" ", flush=True)
            file_id = upload_to_drive(filepath, filename)
            if not file_id:
                print("ERROR")
                continue
            print(f"OK ({file_id[:12]}...)")

            queue_item = next((q for q in gen_queue if q["id"] == shot_id), None)
            if queue_item:
                write_rework_to_sheet(queue_item["row"], file_id)
                print(f"    -> Row {queue_item['row']}: rework written to cols M/H")

            time.sleep(0.5)

    print(f"\n{'='*60}")
    print(f"REWORK COMPLETE")
    print(f"  Reworked: {len(all_downloads)}")
    print(f"{'='*60}")


async def main():
    parser = argparse.ArgumentParser(
        description="Generate shot-division images via Freepik"
    )
    parser.add_argument("--start", type=int, default=CONFIG["start_row"],
                        help=f"Start row (default: {CONFIG['start_row']})")
    parser.add_argument("--end", type=int, default=CONFIG["end_row"],
                        help=f"End row (default: {CONFIG['end_row']})")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview what would be generated")
    parser.add_argument("--no-char", action="store_true",
                        help="Disable character selection (text-only prompts)")
    parser.add_argument("--rework", action="store_true",
                        help="Run rework mode for flagged rows")
    args = parser.parse_args()

    if args.rework:
        # Rework rows with their reasons
        rework_rows = {
            # Split screen
            229: "split screen", 235: "split screen", 241: "split screen",
            247: "split screen", 253: "split screen", 259: "split screen",
            # Extreme close-ups
            174: "extreme close-up", 178: "extreme close-up", 180: "extreme close-up",
            182: "extreme close-up", 184: "extreme close-up", 190: "extreme close-up",
            192: "extreme close-up", 196: "extreme close-up", 205: "extreme close-up",
            226: "extreme close-up", 230: "extreme close-up", 231: "extreme close-up",
            234: "extreme close-up", 249: "extreme close-up", 257: "extreme close-up",
            276: "extreme close-up", 290: "extreme close-up", 333: "extreme close-up",
            335: "extreme close-up", 336: "extreme close-up", 337: "extreme close-up",
            347: "extreme close-up", 395: "extreme close-up", 416: "extreme close-up",
            418: "extreme close-up", 420: "extreme close-up", 423: "extreme close-up",
            468: "extreme close-up", 471: "extreme close-up", 491: "extreme close-up",
            520: "extreme close-up", 521: "extreme close-up", 550: "extreme close-up",
            573: "extreme close-up", 579: "extreme close-up", 585: "extreme close-up",
            588: "extreme close-up", 590: "extreme close-up",
            # Text visible
            197: "text visible", 199: "text visible", 200: "text visible",
            220: "text visible", 334: "text visible", 340: "text visible",
            369: "text visible", 372: "text visible", 374: "text visible",
            375: "text visible", 382: "text visible", 383: "text visible",
            386: "text visible", 388: "text visible", 392: "text visible",
            394: "text visible", 397: "text visible", 398: "text visible",
            400: "text visible", 406: "text visible", 410: "text visible",
            412: "text visible", 505: "text visible", 517: "text visible",
            522: "text visible",
        }
        await run_reworks(rework_rows, dry_run=args.dry_run, use_refs=not args.no_char)
    else:
        await run(args.start, args.end, dry_run=args.dry_run, use_refs=not args.no_char)


if __name__ == "__main__":
    asyncio.run(main())
