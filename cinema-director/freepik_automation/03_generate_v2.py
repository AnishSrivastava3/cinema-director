#!/usr/bin/env python3
"""
V2 Generation: Consistent images using existing preview images as style references.

Uses each row's existing reference image as a Style reference so the AI
maintains the same characters, costumes, locations, and color palette.

Writes to new columns:
  V = V2 Preview (=IMAGE formula)
  W = V2 Image Link (Drive link)

Usage:
  uv run --with playwright,requests python3 03_generate_v2.py
  uv run --with playwright,requests python3 03_generate_v2.py --start 170 --end 200
  uv run --with playwright,requests python3 03_generate_v2.py --dry-run
"""
import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
import urllib.request
import ssl

sys.stdout.reconfigure(line_buffering=True)

# ─── Config ──────────────────────────────────────────────────────────────────
CONFIG = json.loads(Path("config.json").read_text())

TARGET_SHEET = CONFIG["target_sheet_id"]
TARGET_TAB = CONFIG["target_tab"]
SOURCE_SHEET = CONFIG["source_sheet_id"]
DRIVE_FOLDER_ID = CONFIG["drive_folder_id"]
PROFILE_DIR = CONFIG["freepik_profile_dir"]
BRAVE_PATH = CONFIG["brave_path"]
MODEL = CONFIG.get("model", "Google Nano Banana Pro")

GENERATOR_URL = "https://www.freepik.com/pikaso/ai-image-generator"
HISTORY_URL = "https://www.freepik.com/pikaso/projects/history"
HISTORY_API = (
    "https://www.freepik.com/pikaso/api/projects/files/recent"
    "?page={page}&per_page=50"
    "&exclude_tool_name%5B%5D=upload&exclude_tool_name%5B%5D=video"
)

IMAGES_DIR = Path("generated_images_v2")
IMAGES_DIR.mkdir(exist_ok=True)
PFM_CACHE = Path("pfm_cache")
PFM_CACHE.mkdir(exist_ok=True)

# ─── Character name mapping ──────────────────────────────────────────────────
# Provide via config.json key "freepik_name_map_lower". Example:
#   "freepik_name_map_lower": {"jane doe": "Jane", "jane": "Jane"}
FREEPIK_NAME_MAP = CONFIG.get("freepik_name_map_lower", {})


def get_freepik_name(character_label):
    if not character_label:
        return ""
    label = character_label.strip().lower()
    if label in ("ps", "ps1", "ps2", "", "narrator vo", "narrator"):
        return ""
    return FREEPIK_NAME_MAP.get(label, "")


# ─── GWS helpers ─────────────────────────────────────────────────────────────
def gws(cmd_args, stdin_data=None, timeout=90, retries=2):
    cmd = ["uvx", "gws-cli"] + cmd_args
    for attempt in range(retries + 1):
        try:
            r = subprocess.run(cmd, input=stdin_data, capture_output=True,
                               text=True, timeout=timeout)
            if r.stdout.strip():
                result = json.loads(r.stdout)
                time.sleep(0.3)
                return result
        except Exception:
            if attempt < retries:
                time.sleep(3)
    return None


def gws_read(sheet_id, range_str):
    result = gws(["sheets", "read", sheet_id, range_str])
    if not result:
        return []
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


# ─── Download reference image ────────────────────────────────────────────────
def download_pfm_image(url):
    """Download a reference image to local cache. Returns local path or None."""
    if not url or not url.startswith("http"):
        return None
    md5 = hashlib.md5(url.encode()).hexdigest()[:12]
    ext = ".jpg" if "leonardo" in url else ".png"
    local_path = PFM_CACHE / f"pfm_{md5}{ext}"
    if local_path.exists() and local_path.stat().st_size > 1000:
        return local_path

    try:
        ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
        })
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            data = resp.read()
            local_path.write_bytes(data)
            return local_path if len(data) > 1000 else None
    except Exception:
        # Silently skip failed downloads — they'll be retried per-row later
        return None


# ─── V2 Prompt builder ───────────────────────────────────────────────────────
def build_v2_prompt(subtitle, character, scene_heading, scene_index=0):
    """
    Build a simple, consistent prompt that lets the Style Reference do the heavy lifting.

    Unlike V1 which was overloaded with A24/film stock/moody aesthetics,
    V2 keeps it simple: describe the scene action, let the PFM image
    reference handle the visual consistency (location, costume, color palette).
    """
    # Parse scene heading for location context
    loc_type = "interior"
    if scene_heading:
        h = scene_heading.upper()
        if "EXT" in h or "EXTERIOR" in h:
            loc_type = "exterior"

    # Determine if dialogue or narrator
    is_dialogue = bool(character and character.strip() and
                       character.strip().lower() not in ("narrator vo", "narrator", "ps", "ps1", "ps2"))

    # Shot type — simple cycling, medium framing, never extreme close-ups
    if is_dialogue:
        shots = [
            "medium close-up shot, character from chest up, looking at conversation partner off-screen",
            "over-the-shoulder shot, speaker visible in 3/4 profile",
            "medium shot, character from waist up, natural conversational pose",
            "two-shot, both characters visible, one speaking",
            "medium close-up, subtle expression visible, character in profile",
            "medium shot with environment visible behind character",
        ]
    else:
        shots = [
            "medium wide shot, character in environment",
            "medium shot, character from waist up with surroundings visible",
            "wide shot establishing the scene and atmosphere",
            "medium shot, character observed naturally in the space",
            "environmental portrait, character grounded in location",
            "wide establishing shot with character in context",
        ]
    shot = shots[scene_index % len(shots)]

    # Build simple prompt
    parts = [
        f"Cinematic still frame. {shot}.",
        f"Scene: {subtitle.strip()}.",
    ]

    if character and is_dialogue:
        parts.append(f"Character: {character.strip()} speaking.")

    # Simple quality tokens — no A24/dark/moody language
    parts.append(
        "Photorealistic, natural lighting matching the reference image, "
        "consistent character appearance and costume from reference, "
        "same location and color palette as reference. "
        "No text, no words, no letters, no watermark, no split screen."
    )

    prompt = " ".join(parts)
    prompt = re.sub(r'\s+', ' ', prompt).strip()
    return prompt


# ─── Drive upload ─────────────────────────────────────────────────────────────
def upload_to_drive(filepath, filename):
    r = gws(["drive", "upload", str(filepath), "-f", DRIVE_FOLDER_ID, "-n", filename], timeout=120)
    if not r:
        return None
    file_id = r.get("file", {}).get("id", "")
    if file_id:
        gws(["drive", "share", file_id, "--type", "anyone", "--role", "reader"], timeout=30)
    return file_id


def write_v2_to_sheet(row_num, file_id):
    """Write V2 image to Column V (preview) and W (link)."""
    drive_link = f"https://drive.google.com/file/d/{file_id}/view"
    preview = f'=IMAGE("https://drive.google.com/thumbnail?id={file_id}&sz=w200")'
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!V{row_num}", "--stdin"],
        stdin_data=json.dumps([[preview]]))
    gws(["sheets", "write", TARGET_SHEET,
         f"'{TARGET_TAB}'!W{row_num}", "--stdin"],
        stdin_data=json.dumps([[drive_link]]))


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
    # Also dismiss any video overlay modals
    try:
        video_close = page.locator("[data-cy='video-modal-close-button-desktop']")
        if await video_close.count() > 0 and await video_close.is_visible():
            await video_close.click(force=True)
            await asyncio.sleep(0.5)
    except:
        pass
    for _ in range(3):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)


async def upload_style_reference(page, local_image_path):
    """Upload an image as Style reference."""
    global _current_style_ref
    path_str = str(local_image_path)

    if path_str == _current_style_ref:
        return True

    try:
        style_btn = page.locator("[data-cy='reference-style-placeholder']")
        if await style_btn.count() == 0:
            # Style ref might already be set, try the add button
            add_btn = page.locator("[data-cy='reference-add-button']")
            if await add_btn.count() > 0:
                await add_btn.click(force=True)
                await asyncio.sleep(2)
                style_tab = page.locator("[data-cy='reference-sidebar-style']")
                if await style_tab.count() > 0:
                    await style_tab.click(force=True)
                    await asyncio.sleep(1)
            else:
                return False
        else:
            await style_btn.click(force=True)
            await asyncio.sleep(2)

        uploads_tab = page.locator("[data-cy='reference-sidebar-upload']")
        if await uploads_tab.count() > 0:
            await uploads_tab.click(force=True)
            await asyncio.sleep(1.5)

        file_input = page.locator("[data-cy='advanced-selection-upload-file-input']")
        if await file_input.count() > 0:
            await file_input.set_input_files(path_str)
            await asyncio.sleep(3)
        else:
            await _dismiss_modal(page)
            return False

        # Select the first uploaded image
        await asyncio.sleep(2)
        upload_items = page.locator("[data-cy='advanced-selection-modal'] img").first
        if await upload_items.count() > 0:
            await upload_items.click(force=True)
            await asyncio.sleep(1.5)

        # Remove any overlay blocking clicks, then click "Add" to confirm
        try:
            await page.evaluate("document.querySelectorAll('.backdrop-blur-md, .backdrop-filter').forEach(el => el.remove())")
        except:
            pass
        add_btn = page.locator("button:has-text('Add')").first
        if await add_btn.count() > 0 and await add_btn.is_visible():
            await add_btn.click(force=True)
            await asyncio.sleep(2)
        else:
            await _dismiss_modal(page)

        _current_style_ref = path_str
        print(f"    Style ref: {Path(path_str).name}")
        return True

    except Exception as e:
        print(f"    WARNING: Style ref failed: {e}")
        try:
            await _dismiss_modal(page)
        except:
            pass
        return False


async def remove_style_reference(page):
    """Remove current style reference."""
    global _current_style_ref
    if not _current_style_ref:
        return
    try:
        style_area = page.locator("[data-cy='reference-style-placeholder']")
        if await style_area.count() > 0:
            remove_btn = style_area.locator("[aria-label='Remove'], [aria-label='Delete'], button:has-text('×')").first
            if await remove_btn.count() > 0:
                await remove_btn.click(force=True)
                await asyncio.sleep(0.5)
                _current_style_ref = ""
    except:
        pass


async def _dismiss_modal(page):
    """Aggressively close any open modal/overlay/sidebar."""
    # Remove backdrop-blur overlay via JS (this blocks pointer events)
    try:
        await page.evaluate("""
            document.querySelectorAll('.backdrop-blur-md, .backdrop-filter, [class*="backdrop-blur"]').forEach(el => el.remove());
            document.querySelectorAll('.fixed.inset-0').forEach(el => {
                if (el.style.zIndex >= 40 || el.className.includes('z-[50]') || el.className.includes('bg-black')) {
                    el.remove();
                }
            });
        """)
        await asyncio.sleep(0.3)
    except:
        pass
    # Try video modal close button
    try:
        video_close = page.locator("[data-cy='video-modal-close-button-desktop']")
        if await video_close.count() > 0 and await video_close.is_visible():
            await video_close.click(force=True)
            await asyncio.sleep(0.5)
    except:
        pass
    # Try advanced selection modal
    try:
        modal = page.locator("[data-cy='advanced-selection-modal']")
        if await modal.count() > 0 and await modal.is_visible():
            close_btn = modal.locator("[aria-label='Close'], button:has-text('×'), [data-cy*='close']").first
            if await close_btn.count() > 0:
                await close_btn.click(force=True)
                await asyncio.sleep(0.5)
    except:
        pass
    # Try any dialog
    try:
        dialog = page.locator("[role='dialog']")
        if await dialog.count() > 0 and await dialog.is_visible():
            close = dialog.locator("[aria-label='Close'], button:has-text('×')").first
            if await close.count() > 0:
                await close.click(force=True)
                await asyncio.sleep(0.3)
    except:
        pass
    # Try headless UI portal (video overlays etc)
    try:
        portal = page.locator("#headlessui-portal-root")
        if await portal.count() > 0:
            close = portal.locator("button").first
            if await close.count() > 0 and await close.is_visible():
                await close.click(force=True)
                await asyncio.sleep(0.3)
    except:
        pass
    # Escape multiple times to close sidebars/panels/modals
    for _ in range(5):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.2)
    # Click on the CENTER of the page to close any sidebar panel
    await page.mouse.click(720, 450)
    await asyncio.sleep(0.5)


_current_freepik_char = ""
_current_style_ref = ""


async def select_character(page, character_label):
    """Select a Freepik My Character by name."""
    global _current_freepik_char
    fpk_name = get_freepik_name(character_label)
    if not fpk_name:
        return
    if fpk_name == _current_freepik_char:
        return

    try:
        char_btn = page.locator("[data-cy='reference-character-placeholder']")
        if await char_btn.count() > 0:
            await char_btn.click(force=True)
            await asyncio.sleep(2)
        else:
            add_btn = page.locator("[data-cy='reference-add-button']")
            if await add_btn.count() > 0:
                await add_btn.click(force=True)
                await asyncio.sleep(2)
                char_tab = page.locator("[data-cy='reference-sidebar-character']")
                if await char_tab.count() > 0:
                    await char_tab.click(force=True)
                    await asyncio.sleep(1)

        # Click "My characters" tab if visible
        my_chars = page.locator("text='My characters'").first
        if await my_chars.count() > 0:
            await my_chars.click(force=True)
            await asyncio.sleep(1.5)

        # Find the character by name
        char_item = page.locator(f"text='{fpk_name}'").first
        if await char_item.count() > 0:
            await char_item.click(force=True)
            await asyncio.sleep(1.5)
            _current_freepik_char = fpk_name
            print(f"    Character: {fpk_name}")
        else:
            print(f"    (no character ref for '{fpk_name}')")

        # Always aggressively dismiss
        await _dismiss_modal(page)
        await asyncio.sleep(0.5)

    except Exception as e:
        print(f"    WARNING: Character selection failed: {e}")
        try:
            await _dismiss_modal(page)
        except:
            pass


async def deselect_character(page):
    """Remove current character reference."""
    global _current_freepik_char
    if not _current_freepik_char:
        return
    try:
        char_area = page.locator("[data-cy='reference-character-placeholder']")
        if await char_area.count() > 0:
            remove_btn = char_area.locator("[aria-label='Remove'], [aria-label='Delete'], button:has-text('×')").first
            if await remove_btn.count() > 0:
                await remove_btn.click(force=True)
                await asyncio.sleep(0.5)
                _current_freepik_char = ""
    except:
        pass


# Import model/aspect/resolution setup from main script
from importlib.util import spec_from_file_location, module_from_spec
_spec = spec_from_file_location("gen", str(Path(__file__).parent / "02_generate_images.py"))
_mod = module_from_spec(_spec)
# We won't exec the module, just reuse the setup functions inline

async def _setup_model(page):
    """Select Google Nano Banana Pro model."""
    try:
        print(f"Selecting model: {MODEL}...")
        trigger = page.locator("[data-cy='tti-mode-selector-v3-trigger']")
        if await trigger.count() == 0:
            return
        current = (await trigger.inner_text(timeout=5000)).strip()
        if MODEL in current:
            print(f"  Already on {MODEL}")
            return
        await trigger.click()
        await asyncio.sleep(2)
        all_btn = page.locator("[data-cy='ai-model-selector-show-all-button']")
        if await all_btn.count() > 0:
            await all_btn.click()
            await asyncio.sleep(2)
        btn = page.locator("[data-cy='ai-model-item-imagen-nano-banana-2']")
        if await btn.count() > 0:
            await btn.click()
            await asyncio.sleep(2)
            print(f"  Selected {MODEL}")
        else:
            print(f"  WARNING: Model not found")
            await page.keyboard.press("Escape")
    except Exception as e:
        print(f"  Model setup skipped: {e}")


async def _setup_aspect_ratio(page):
    """Set 16:9 aspect ratio."""
    try:
        ar_btn = page.locator("[data-cy='image-aspect-ratio-input']")
        if await ar_btn.count() == 0:
            return
        current = (await ar_btn.inner_text(timeout=5000)).strip()
        if "16:9" in current:
            return
        await ar_btn.click()
        await asyncio.sleep(1.5)
        option = page.locator("[data-cy='popover-option']:has-text('16:9')")
        if await option.count() > 0:
            await option.click()
            await asyncio.sleep(1)
            print("  Aspect ratio: 16:9")
    except Exception as e:
        print(f"  Aspect ratio setup skipped: {e}")


async def _setup_resolution(page):
    """Set 2K resolution."""
    try:
        res_btn = page.locator("[data-cy='image-resolution-input']")
        if await res_btn.count() == 0:
            print("  Resolution selector not found, skipping")
            return
        current = (await res_btn.inner_text(timeout=5000)).strip()
        if "2K" in current:
            return
        await res_btn.click()
        await asyncio.sleep(1.5)
        option = page.locator("[data-cy='popover-option']:has-text('2K')")
        if await option.count() > 0:
            await option.click()
            await asyncio.sleep(1)
            print("  Resolution: 2K")
    except Exception as e:
        print(f"  Resolution setup skipped: {e}")


def soften_prompt(prompt):
    """Truncate if too long for Freepik's input."""
    if len(prompt) > 1500:
        prompt = prompt[:1500]
    return prompt


# ─── Build generation queue ──────────────────────────────────────────────────
def get_v2_queue(start_row, end_row):
    """Read rows and build V2 generation queue using PFM images as references."""
    # Read target sheet for subtitles, characters, scene headings, and all 3 PFM image columns
    rows = gws_read(TARGET_SHEET, f"'{TARGET_TAB}'!A{start_row}:M{end_row}")
    if not rows:
        print("ERROR: Could not read sheet data")
        return []

    gen_queue = []
    current_scene_heading = ""
    scene_index = 0

    for i, row in enumerate(rows):
        actual_row = start_row + i
        scene_heading = row[1].strip() if len(row) > 1 else ""
        character = row[2].strip() if len(row) > 2 else ""
        subtitle = row[3].strip() if len(row) > 3 else ""

        # Get PFM image URLs from columns K, L, M (indices 10, 11, 12)
        # Use first available as style reference
        pfm_k = row[10].strip() if len(row) > 10 and row[10] else ""
        pfm_l = row[11].strip() if len(row) > 11 and row[11] else ""
        pfm_m = row[12].strip() if len(row) > 12 and row[12] else ""
        pfm_url = pfm_k or pfm_l or pfm_m  # first available

        if scene_heading and scene_heading != current_scene_heading:
            current_scene_heading = scene_heading
            scene_index = 0

        if not subtitle:
            continue

        # Build V2 prompt
        prompt = build_v2_prompt(subtitle, character, current_scene_heading, scene_index)
        freepik_name = get_freepik_name(character)

        gen_queue.append({
            "id": f"v2_row{actual_row}",
            "row": actual_row,
            "character": character,
            "freepik_name": freepik_name,
            "subtitle": subtitle[:60],
            "prompt": prompt,
            "pfm_url": pfm_url,
        })
        scene_index += 1

    # Report coverage
    with_ref = sum(1 for q in gen_queue if q["pfm_url"])
    print(f"  PFM reference coverage: {with_ref}/{len(gen_queue)} rows have style ref images")

    return gen_queue


# ─── Download helper ─────────────────────────────────────────────────────────
def _download_via_python(url, filepath):
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    })
    try:
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
            data = resp.read()
            filepath.write_bytes(data)
            return len(data)
    except:
        return 0


async def download_from_history(page, batch):
    """Download generated images from Freepik history API."""
    await page.goto(HISTORY_URL, timeout=90000, wait_until="domcontentloaded")
    await asyncio.sleep(5)
    await dismiss_modals(page)

    all_items = []
    for pg in range(1, 6):
        try:
            response = await page.request.get(HISTORY_API.format(page=pg))
            data = json.loads(await response.text())
            items = data.get("data", [])
            all_items.extend(items)
            if len(items) < 50:
                break
        except:
            break
    print(f"  Fetched {len(all_items)} items from history")

    def norm(s):
        return " ".join(s.lower().split())

    downloads = {}
    for item_data in batch:
        shot_id = item_data["id"]
        prompt_norm = norm(soften_prompt(item_data["prompt"]))

        for api_item in all_items:
            name = api_item.get("name", "")
            download_url = api_item.get("download_url", "")
            if not name or not download_url:
                continue

            if norm(name)[:120] == prompt_norm[:120]:
                filepath = IMAGES_DIR / f"{shot_id}.png"
                size = 0
                try:
                    resp = await page.request.get(download_url)
                    body = await resp.body()
                    filepath.write_bytes(body)
                    size = len(body)
                except:
                    size = _download_via_python(download_url, filepath)

                if size > 0:
                    print(f"  Downloaded {shot_id}: {size / 1024:.0f} KB")
                    downloads[shot_id] = {"filepath": filepath, "row": item_data["row"]}
                else:
                    print(f"  FAILED: {shot_id}")
                break

    return downloads


# ─── Main pipeline ───────────────────────────────────────────────────────────
async def run(start_row, end_row, dry_run=False):
    global _current_freepik_char, _current_style_ref

    print(f"\n{'='*60}")
    print(f"SIGNED & BOUND — V2 Generation (PFM Reference-Based)")
    print(f"Rows: {start_row}-{end_row}")
    print(f"{'='*60}")

    gen_queue = get_v2_queue(start_row, end_row)
    print(f"Queue: {len(gen_queue)} images")

    # Pre-download PFM reference images (skip failures quickly)
    pfm_urls = [q["pfm_url"] for q in gen_queue if q.get("pfm_url")]
    unique_urls = list(dict.fromkeys(pfm_urls))  # preserve order, dedupe
    already_cached = sum(1 for u in unique_urls if (PFM_CACHE / f"pfm_{hashlib.md5(u.encode()).hexdigest()[:12]}{'.jpg' if 'leonardo' in u else '.png'}").exists())
    print(f"Pre-downloading PFM refs: {len(unique_urls)} unique ({already_cached} cached)...")
    downloaded = 0
    for idx, url in enumerate(unique_urls):
        result = download_pfm_image(url)
        if result:
            downloaded += 1
        if (idx + 1) % 50 == 0:
            print(f"  Progress: {idx+1}/{len(unique_urls)} checked, {downloaded} available")
    print(f"  PFM refs ready: {downloaded}/{len(unique_urls)}")

    if dry_run:
        for item in gen_queue:
            has_ref = "YES" if item.get("pfm_url") else "NO"
            print(f"  Row {item['row']}: [{item['character'] or 'NAR'}] ref={has_ref}")
            print(f"    {item['prompt'][:100]}...")
        return

    from playwright.async_api import async_playwright

    BATCH_SIZE = 50
    all_downloads = {}
    total = len(gen_queue)
    cursor = 0
    session_num = 0

    while cursor < total:
        session_num += 1
        batch_end = min(cursor + BATCH_SIZE, total)
        batch = gen_queue[cursor:batch_end]
        print(f"\n{'─'*60}")
        print(f"SESSION {session_num}: images {cursor+1}–{batch_end} of {total}")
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

                await page.goto(GENERATOR_URL, timeout=90000, wait_until="domcontentloaded")
                await asyncio.sleep(8)
                await dismiss_modals(page)

                # Wait for the page to be truly ready — prompt input must exist
                page_ready = False
                for wait_attempt in range(10):
                    for selector in ["[contenteditable='true']", "textarea", "[role='textbox']"]:
                        el = page.locator(selector)
                        if await el.count() > 0:
                            page_ready = True
                            break
                    if page_ready:
                        break
                    print(f"  Waiting for page to load... ({wait_attempt+1})")
                    await asyncio.sleep(3)
                    await dismiss_modals(page)

                if not page_ready:
                    print("  ERROR: Page never became ready, skipping session")
                    cursor = batch_end
                    await context.close()
                    continue

                print("  Page ready!")
                await _setup_model(page)
                await _setup_aspect_ratio(page)
                await _setup_resolution(page)
                await asyncio.sleep(1)

                _current_freepik_char = ""
                _current_style_ref = ""
                generated_count = 0

                for batch_idx, item in enumerate(batch):
                    global_idx = cursor + batch_idx
                    prompt = soften_prompt(item["prompt"])
                    print(f"\n[{global_idx+1}/{total}] Row {item['row']} [{item['character'] or 'NAR'}]")
                    print(f"  {item['subtitle']}")

                    try:
                        # Upload PFM image as style reference
                        pfm_url = item.get("pfm_url", "")
                        if pfm_url:
                            local_pfm = download_pfm_image(pfm_url)
                            if local_pfm:
                                await upload_style_reference(page, local_pfm)
                                # Force-close any remaining sidebar/panel
                                await _dismiss_modal(page)
                                await asyncio.sleep(1)
                        elif _current_style_ref:
                            await remove_style_reference(page)

                        # Find prompt input
                        prompt_el = None
                        for selector in ["[contenteditable='true']", "textarea", "[role='textbox']"]:
                            el = page.locator(selector)
                            if await el.count() > 0:
                                prompt_el = el.first
                                break

                        if not prompt_el:
                            # Last resort: dismiss everything and try again
                            print("  Prompt not found, dismissing all overlays...")
                            await _dismiss_modal(page)
                            await asyncio.sleep(2)
                            for selector in ["[contenteditable='true']", "textarea", "[role='textbox']"]:
                                el = page.locator(selector)
                                if await el.count() > 0:
                                    prompt_el = el.first
                                    break

                        if not prompt_el:
                            print("  ERROR: Prompt input not found! Reloading page...")
                            await page.goto(GENERATOR_URL, timeout=90000, wait_until="domcontentloaded")
                            await asyncio.sleep(8)
                            await dismiss_modals(page)
                            _current_style_ref = ""
                            _current_freepik_char = ""
                            continue

                        await prompt_el.click()
                        await page.keyboard.press("Meta+a")
                        await asyncio.sleep(0.2)
                        await page.keyboard.press("Backspace")
                        await asyncio.sleep(0.3)
                        await prompt_el.fill(prompt)
                        await asyncio.sleep(0.5)

                        # Remove overlays and click Generate
                        try:
                            await page.evaluate("document.querySelectorAll('.backdrop-blur-md, .backdrop-filter, .fixed.inset-0').forEach(el => { if(el.className.includes('backdrop') || el.className.includes('bg-black')) el.remove() })")
                        except:
                            pass
                        gen_btn = page.locator("[data-cy='generate-button']")
                        if await gen_btn.count() == 0:
                            gen_btn = page.locator("[data-cy='tti-generate-button']")
                        if await gen_btn.count() == 0:
                            gen_btn = page.locator("button:has-text('Generate')").first
                        await gen_btn.click(force=True)
                        print("  Generating...", end=" ", flush=True)

                        try:
                            await page.wait_for_selector(
                                "[data-cy='pikaso-canvas-image'], [data-cy='generate-button']:not([disabled]), img[class*='generated'], img[class*='result']",
                                timeout=45000, state="visible"
                            )
                            await asyncio.sleep(3)
                            print("OK")
                            generated_count += 1
                        except:
                            print("TIMEOUT (image may still be generating)")
                            generated_count += 1  # count it anyway since Generate was clicked

                        await asyncio.sleep(2)

                    except Exception as img_err:
                        print(f"  ERROR on row {item['row']}: {img_err}")
                        # Try to recover by dismissing modals
                        try:
                            await _dismiss_modal(page)
                        except:
                            pass
                        await asyncio.sleep(2)
                        continue

                # Download batch from history
                if generated_count > 0:
                    print(f"\nDownloading batch from history ({generated_count} generated)...")
                    downloads = await download_from_history(page, batch)
                    all_downloads.update(downloads)
                    print(f"  Batch downloaded: {len(downloads)}")
                else:
                    print(f"\nNo images generated in this batch, skipping download")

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

    # Upload to Drive and write to sheet
    if all_downloads:
        print(f"\n{'='*60}")
        print(f"UPLOADING {len(all_downloads)} V2 IMAGES TO DRIVE")
        print(f"{'='*60}")

        for shot_id, dl_info in sorted(all_downloads.items()):
            filepath = dl_info["filepath"]
            row_num = dl_info["row"]
            filename = f"{shot_id}.png"

            print(f"  Uploading {filename}...", end=" ", flush=True)
            file_id = upload_to_drive(str(filepath), filename)
            if not file_id:
                print("ERROR")
                continue
            print(f"OK")
            write_v2_to_sheet(row_num, file_id)
            print(f"    -> Row {row_num}: V2 written to cols V/W")
            time.sleep(0.3)

    print(f"\n{'='*60}")
    print(f"V2 GENERATION COMPLETE")
    print(f"  Total: {total}")
    print(f"  Downloaded: {len(all_downloads)}")
    print(f"{'='*60}")


async def main():
    parser = argparse.ArgumentParser(description="V2 Generation with PFM references")
    parser.add_argument("--start", type=int, default=CONFIG["start_row"])
    parser.add_argument("--end", type=int, default=CONFIG["end_row"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    await run(args.start, args.end, dry_run=args.dry_run)


if __name__ == "__main__":
    asyncio.run(main())
