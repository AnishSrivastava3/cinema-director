#!/usr/bin/env python3
"""
Download character, location, and costume reference images locally.
These are used as Freepik reference inputs for face/style consistency.

Usage:
  uv run --with requests python3 01_download_refs.py
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

CONFIG = json.loads(Path("config.json").read_text())
SOURCE_SHEET = CONFIG["source_sheet_id"]

REFS_DIR = Path("character_refs")
REFS_DIR.mkdir(exist_ok=True)
LOCATIONS_DIR = Path("location_refs")
LOCATIONS_DIR.mkdir(exist_ok=True)

# Character name normalization for filenames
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
            size_kb = len(resp.content) / 1024
            print(f"    Downloaded: {filepath.name} ({size_kb:.0f} KB)")
            return True
        else:
            print(f"    SKIP (status={resp.status_code}, size={len(resp.content)}): {url[:80]}")
            return False
    except Exception as e:
        print(f"    ERROR: {e}")
        return False


def download_character_refs():
    """Download all character reference images from FINAL CANVAS."""
    print("=" * 60)
    print("DOWNLOADING CHARACTER REFERENCE IMAGES")
    print("=" * 60)

    rows = gws_read(SOURCE_SHEET, "'FINAL CANVAS'!A1:O18")
    if not rows:
        print("ERROR: Could not read FINAL CANVAS")
        return {}

    char_refs = {}  # {character_name: [filepath1, filepath2, ...]}
    headers = rows[0]

    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        char_name = row[0].strip()
        char_key = safe_name(char_name)
        char_dir = REFS_DIR / char_key
        char_dir.mkdir(exist_ok=True)

        print(f"\n{char_name}:")
        urls = []
        for i, cell in enumerate(row):
            if isinstance(cell, str) and cell.startswith("http"):
                urls.append(cell)

        if not urls:
            print("  No reference images found")
            continue

        filepaths = []
        for j, url in enumerate(urls):
            ext = "jpg" if "jpg" in url.lower() else "png"
            filepath = char_dir / f"ref_{j+1}.{ext}"
            if filepath.exists():
                print(f"    Already exists: {filepath.name}")
                filepaths.append(filepath)
            elif download_image(url, filepath):
                filepaths.append(filepath)
            time.sleep(0.3)

        char_refs[char_name] = [str(p) for p in filepaths]
        print(f"  Total: {len(filepaths)} references")

    # Save catalog
    catalog_path = REFS_DIR / "catalog.json"
    catalog_path.write_text(json.dumps(char_refs, indent=2))
    print(f"\nCatalog saved: {catalog_path}")
    return char_refs


def download_location_refs():
    """Download location reference images from LOCATIONS tab."""
    print("\n" + "=" * 60)
    print("DOWNLOADING LOCATION REFERENCE IMAGES")
    print("=" * 60)

    rows = gws_read(SOURCE_SHEET, "'LOCATIONS'!A1:F30")
    if not rows:
        print("ERROR: Could not read LOCATIONS")
        return {}

    loc_refs = {}
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        loc_name = row[0].strip()
        loc_key = safe_name(loc_name)

        urls = []
        for cell in row:
            if isinstance(cell, str) and cell.startswith("http"):
                urls.append(cell)

        if not urls:
            continue

        print(f"\n{loc_name}:")
        filepaths = []
        for j, url in enumerate(urls):
            ext = "jpg" if "jpg" in url.lower() else "png"
            filepath = LOCATIONS_DIR / f"{loc_key}_ref_{j+1}.{ext}"
            if filepath.exists():
                print(f"    Already exists: {filepath.name}")
                filepaths.append(filepath)
            elif download_image(url, filepath):
                filepaths.append(filepath)
            time.sleep(0.3)

        loc_refs[loc_name] = [str(p) for p in filepaths]
        print(f"  Total: {len(filepaths)} references")

    catalog_path = LOCATIONS_DIR / "catalog.json"
    catalog_path.write_text(json.dumps(loc_refs, indent=2))
    print(f"\nCatalog saved: {catalog_path}")
    return loc_refs


def main():
    char_refs = download_character_refs()
    loc_refs = download_location_refs()

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Characters with refs: {len(char_refs)}")
    print(f"Locations with refs:  {len(loc_refs)}")
    total_images = sum(len(v) for v in char_refs.values()) + sum(len(v) for v in loc_refs.values())
    print(f"Total images downloaded: {total_images}")


if __name__ == "__main__":
    main()
