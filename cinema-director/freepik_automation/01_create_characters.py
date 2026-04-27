#!/usr/bin/env python3
"""
PHASE 1: Create all characters on Freepik from FINAL CANVAS reference images.

Downloads character reference images from the source sheet, then uses
Freepik's "Create Character" feature to register each character for
face-consistent image generation.

Usage:
  uv run --with playwright,requests python3 01_create_characters.py
  uv run --with playwright,requests python3 01_create_characters.py --dry-run
  uv run --with playwright,requests python3 01_create_characters.py --only "Jane Doe,John Smith"

Prerequisites:
  - Freepik session active: run 00_freepik_login.py from Nitro Automation first
"""
import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.stdout.reconfigure(line_buffering=True)

CONFIG = json.loads(Path("config.json").read_text())
SOURCE_SHEET = CONFIG["source_sheet_id"]
PROFILE_DIR = CONFIG["freepik_profile_dir"]
BRAVE_PATH = CONFIG["brave_path"]
GENERATOR_URL = "https://www.freepik.com/pikaso/ai-image-generator"

REFS_DIR = Path("character_refs")
REFS_DIR.mkdir(exist_ok=True)

# Gender + Freepik-name mappings are project-specific.
# Provide them via config.json keys: "gender_map" and "freepik_name_map".
# Example:
#   "gender_map": {"Jane Doe": "Female", "John Smith": "Male"},
#   "freepik_name_map": {"Jane Doe": "Jane", "John Smith": "John"}
# Freepik character names must be single-word identifiers (no spaces).
GENDER_MAP = CONFIG.get("gender_map", {})
FREEPIK_NAME_MAP = CONFIG.get("freepik_name_map", {})


def safe_name(name):
    return re.sub(r'[^a-zA-Z0-9_]', '_', name.strip().lower()).strip('_')


def gws_read(sheet_id, range_str):
    r = subprocess.run(
        ["uvx", "gws-cli", "sheets", "read", sheet_id, range_str],
        capture_output=True, text=True, timeout=60,
    )
    data = json.loads(r.stdout)
    vals = data.get("values", {})
    if isinstance(vals, dict):
        raw = vals.get("data", "")
        if isinstance(raw, str):
            return json.loads(raw) if raw else []
        return raw
    return vals


def download_image(url, filepath):
    """Download an image URL to local file."""
    try:
        resp = requests.get(url, timeout=30, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
        })
        if resp.status_code == 200 and len(resp.content) > 1000:
            filepath.write_bytes(resp.content)
            return True
        return False
    except Exception:
        return False


def get_characters_with_refs():
    """Read FINAL CANVAS and download reference images for each character."""
    rows = gws_read(SOURCE_SHEET, "'FINAL CANVAS'!A1:O18")
    if not rows:
        print("ERROR: Could not read FINAL CANVAS")
        return []

    characters = []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue

        char_name = row[0].strip()
        char_key = safe_name(char_name)
        char_dir = REFS_DIR / char_key
        char_dir.mkdir(exist_ok=True)

        # Collect all image URLs from the row
        urls = []
        for cell in row:
            if isinstance(cell, str) and cell.startswith("http"):
                urls.append(cell)

        if not urls:
            print(f"  {char_name}: No reference images — skipping")
            continue

        # Download images
        filepaths = []
        for j, url in enumerate(urls):
            ext = "jpg" if "jpg" in url.lower() else "png"
            filepath = char_dir / f"ref_{j+1}.{ext}"
            if filepath.exists() and filepath.stat().st_size > 1000:
                filepaths.append(str(filepath.resolve()))
            elif download_image(url, filepath):
                filepaths.append(str(filepath.resolve()))
                print(f"  Downloaded: {char_name} ref_{j+1}")
            time.sleep(0.3)

        gender = GENDER_MAP.get(char_name, "Male")
        freepik_name = FREEPIK_NAME_MAP.get(char_name, char_name.replace(" ", ""))
        characters.append({
            "name": char_name,
            "freepik_name": freepik_name,
            "gender": gender,
            "ref_images": filepaths,
        })
        print(f"  {char_name}: {len(filepaths)} refs, gender={gender}")

    return characters


async def dismiss_modals(page):
    for btn_text in ["OK", "Close", "Dismiss", "No thanks", "Not now", "Got it"]:
        try:
            btn = page.locator(f"button:has-text('{btn_text}')").first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(force=True)
                await asyncio.sleep(0.5)
        except:
            pass
    for _ in range(3):
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.3)


async def create_character_on_freepik(page, name, gender, ref_images):
    """
    Create a single character on Freepik.

    Flow:
    1. Click "Character" in references sidebar
    2. Click "+ New character"
    3. Upload reference images (using the multi-file input)
    4. Fill name and gender
    5. Click "Create your character"
    """
    print(f"\n  Creating: {name} ({gender}, {len(ref_images)} refs)")

    # Step 1: Open Character references panel
    # The "Character" label is a <span class="text-2xs"> in the sidebar
    # First check if we're already on the Character panel (has "My Characters" visible)
    my_chars = page.get_by_text("My Characters", exact=True)
    if await my_chars.count() > 0 and await my_chars.first.is_visible():
        print("    Already on Character panel")
    else:
        char_btn = page.get_by_text("Character", exact=True)
        count = await char_btn.count()
        print(f"    'Character' matches: {count}")
        if count > 0:
            # Try each match until one is visible and clickable
            clicked = False
            for idx in range(count):
                el = char_btn.nth(idx)
                try:
                    if await el.is_visible():
                        await el.scroll_into_view_if_needed()
                        await el.click()
                        clicked = True
                        await asyncio.sleep(2)
                        break
                except Exception as e:
                    print(f"    Match {idx} failed: {e}")
            if not clicked:
                # Debug: take screenshot and dump state
                await page.screenshot(path="/tmp/freepik_char_btn_fail.png")
                print("    ERROR: Could not click 'Character' button (none visible)")
                print("    Screenshot: /tmp/freepik_char_btn_fail.png")
                return False
        else:
            await page.screenshot(path="/tmp/freepik_no_char_btn.png")
            print("    ERROR: No 'Character' text found on page")
            print("    Screenshot: /tmp/freepik_no_char_btn.png")
            return False

    # Step 2: Click "New character" button
    await page.screenshot(path="/tmp/freepik_step2_before.png")
    # First switch to "My Characters" tab if not already there
    my_chars_tab = page.get_by_text("My Characters", exact=True)
    if await my_chars_tab.count() > 0 and await my_chars_tab.first.is_visible():
        await my_chars_tab.first.click()
        await asyncio.sleep(1)

    new_char_btn = page.get_by_text("New character", exact=True)
    if await new_char_btn.count() == 0 or not await new_char_btn.first.is_visible():
        # Try button variant
        new_char_btn = page.locator("button:has-text('New character')")
    if await new_char_btn.count() > 0 and await new_char_btn.first.is_visible():
        await new_char_btn.first.click()
        await asyncio.sleep(2)
    else:
        await page.screenshot(path="/tmp/freepik_no_new_char.png")
        print("    ERROR: Could not find 'New character' button")
        print("    Screenshot: /tmp/freepik_no_new_char.png")
        return False

    # Step 3: Upload reference images via CDP
    # Two-step process: (a) dispatch drag events to prime the Vue component,
    # (b) use DOM.setFileInputFiles to actually set the files.
    # Playwright's set_input_files alone doesn't trigger Vue's reactivity.
    drop_zone = page.locator("button:has-text('Drop an image or select a file')")
    box = await drop_zone.bounding_box() if await drop_zone.count() > 0 else None
    if not box:
        print("    ERROR: Could not find upload drop zone")
        return False

    cx = int(box["x"] + box["width"] / 2)
    cy = int(box["y"] + box["height"] / 2)

    cdp = await page.context.new_cdp_session(page)
    try:
        await cdp.send("DOM.enable")

        # (a) Dispatch CDP drag events to prime the component
        drag_data = {
            "items": [{"mimeType": "image/jpeg", "data": ""}],
            "files": ref_images,
            "dragOperationsMask": 1,
        }
        await cdp.send("Input.dispatchDragEvent", {"type": "dragEnter", "x": cx, "y": cy, "data": drag_data})
        await asyncio.sleep(0.3)
        await cdp.send("Input.dispatchDragEvent", {"type": "dragOver", "x": cx, "y": cy, "data": drag_data})
        await asyncio.sleep(0.3)
        await cdp.send("Input.dispatchDragEvent", {"type": "drop", "x": cx, "y": cy, "data": drag_data})
        await asyncio.sleep(2)

        # (b) Set files via CDP DOM.setFileInputFiles
        doc = await cdp.send("DOM.getDocument", {"depth": -1})
        root_id = doc["root"]["nodeId"]
        result = await cdp.send("DOM.querySelectorAll", {
            "nodeId": root_id,
            "selector": "input[data-cy='advanced-selection-upload-file-input']"
        })
        node_ids = result.get("nodeIds", [])
        if not node_ids:
            result = await cdp.send("DOM.querySelectorAll", {
                "nodeId": root_id,
                "selector": "input[type='file'][multiple]"
            })
            node_ids = result.get("nodeIds", [])

        if node_ids:
            await cdp.send("DOM.setFileInputFiles", {
                "files": ref_images,
                "nodeId": node_ids[0],
            })
            await asyncio.sleep(3 + len(ref_images))
            # Verify upload succeeded
            upload_ok = await page.get_by_text("Drop an image").count() == 0
            if upload_ok:
                print(f"    Uploaded {len(ref_images)} images")
            else:
                print("    WARNING: Upload may not have registered in UI")
        else:
            print("    ERROR: Could not find file input for upload")
            await cdp.detach()
            return False
    except Exception as e:
        print(f"    ERROR uploading: {e}")
        await cdp.detach()
        return False
    await cdp.detach()

    # Step 4: Fill name — use specific placeholder selector, NOT generic text input
    name_input = page.locator("input[placeholder='Name']")
    if await name_input.count() > 0 and await name_input.first.is_visible():
        await name_input.first.click()
        await name_input.first.fill(name)
        await asyncio.sleep(0.5)
        print(f"    Name set: {name}")
    else:
        print("    WARNING: Could not find name input")

    # Step 5: Set gender — click the Gender dropdown button, then select option
    gender_btn = page.locator("button:has-text('Gender')")
    if await gender_btn.count() > 0 and await gender_btn.first.is_visible():
        await gender_btn.first.click()
        await asyncio.sleep(0.5)
        # Select the gender option from the dropdown
        gender_option = page.get_by_text(gender, exact=True)
        if await gender_option.count() > 0:
            # Click the last match (dropdown option, not the button itself)
            await gender_option.last.click()
            await asyncio.sleep(0.5)
            print(f"    Gender set: {gender}")
    else:
        print("    WARNING: Could not find gender dropdown")

    # Step 6: Click "Create your character" button (shows "Create your character 10" with credit icon)
    create_btn = page.locator("button:has-text('Create your character')")
    if await create_btn.count() > 0 and await create_btn.first.is_visible():
        await create_btn.first.click()
        print(f"    Creating character...")
        # Wait for dialog to close — typically completes in 3-10 seconds
        for attempt in range(24):  # up to ~2 minutes
            await asyncio.sleep(5)
            try:
                if not await create_btn.first.is_visible():
                    print(f"    SUCCESS: {name} created!")
                    return True
            except:
                # Element detached = dialog closed = success
                print(f"    SUCCESS: {name} created!")
                return True

        # Verify via API even if dialog didn't close
        try:
            models = await page.evaluate("""
                async () => {
                    const resp = await fetch('/pikaso/api/custom-models?lang=en_US');
                    const data = await resp.json();
                    return (data.user_custom_models || []).map(m => m.name);
                }
            """)
            char_key = name.lower().replace(" ", "").replace('"', '')
            if any(char_key in m.lower().replace(" ", "") for m in models):
                print(f"    SUCCESS: {name} found in API!")
                return True
        except:
            pass

        print(f"    WARNING: Character creation status uncertain")
        return True
    else:
        print("    ERROR: Could not find 'Create your character' button")
        return False


async def main_async(characters, dry_run=False):
    """Create all characters on Freepik."""
    if dry_run:
        print(f"\n[DRY RUN] Would create {len(characters)} characters:")
        for c in characters:
            print(f"  {c['name']} → @{c['freepik_name']} ({c['gender']}, {len(c['ref_images'])} refs)")
        return

    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR, headless=False, executable_path=BRAVE_PATH,
            viewport={"width": 1440, "height": 900},
            timeout=300000,
            args=["--disable-blink-features=AutomationControlled",
                  "--disable-session-crashed-bubble", "--disable-infobars"],
        )
        page = context.pages[0] if context.pages else await context.new_page()

        print("\nLoading Freepik generator...")
        await page.goto(GENERATOR_URL, timeout=120000, wait_until="domcontentloaded")
        await asyncio.sleep(10)
        await dismiss_modals(page)
        # Wait for the sidebar to be fully loaded
        try:
            await page.wait_for_selector("text=References", timeout=60000)
        except Exception:
            # Retry page load
            print("  Page slow, retrying...")
            await page.reload(timeout=120000, wait_until="domcontentloaded")
            await asyncio.sleep(10)
            await dismiss_modals(page)
            await page.wait_for_selector("text=References", timeout=60000)
        await asyncio.sleep(2)

        # Check which characters already exist
        existing_names = set()
        try:
            existing = await page.evaluate("""
                async () => {
                    try {
                        const resp = await fetch('/pikaso/api/custom-models?lang=en_US');
                        const data = await resp.json();
                        return (data.user_custom_models || []).map(m => m.name.toLowerCase());
                    } catch(e) { return []; }
                }
            """)
            existing_names = set(existing)
            if existing_names:
                print(f"\n  Already created: {', '.join(existing_names)}")
        except:
            pass

        created = 0
        failed = 0
        skipped = 0

        for i, char in enumerate(characters):
            freepik_name = char["freepik_name"]
            print(f"\n[{i+1}/{len(characters)}] {char['name']} → @{freepik_name}")

            # Skip if already exists
            if freepik_name.lower() in existing_names:
                print(f"    SKIP: @{freepik_name} already exists")
                skipped += 1
                continue

            try:
                ok = await create_character_on_freepik(
                    page, freepik_name, char["gender"], char["ref_images"]
                )
                if ok:
                    created += 1
                    existing_names.add(freepik_name.lower())
                else:
                    failed += 1
            except Exception as e:
                print(f"    ERROR: {e}")
                failed += 1

            # Small pause between characters
            await asyncio.sleep(3)
            await dismiss_modals(page)

        await context.close()

    print(f"\n{'='*60}")
    print(f"CHARACTER CREATION COMPLETE")
    print(f"  Created: {created}")
    print(f"  Skipped: {skipped}")
    print(f"  Failed:  {failed}")
    print(f"{'='*60}")


def main():
    parser = argparse.ArgumentParser(description="Create Freepik characters from FINAL CANVAS")
    parser.add_argument("--dry-run", action="store_true", help="Preview without creating")
    parser.add_argument("--only", type=str, help="Comma-separated character names to create")
    args = parser.parse_args()

    print("=" * 60)
    print("PHASE 1: CREATE CHARACTERS ON FREEPIK")
    print("=" * 60)

    print("\nDownloading reference images from FINAL CANVAS...")
    characters = get_characters_with_refs()

    if args.only:
        filter_names = [n.strip().lower() for n in args.only.split(",")]
        characters = [c for c in characters if c["name"].lower() in filter_names]

    print(f"\n{len(characters)} characters to create")

    if not characters:
        print("No characters found!")
        return

    asyncio.run(main_async(characters, dry_run=args.dry_run))


if __name__ == "__main__":
    main()
