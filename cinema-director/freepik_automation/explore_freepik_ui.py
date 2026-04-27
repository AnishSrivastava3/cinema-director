#!/usr/bin/env python3
"""
Explore Freepik UI DOM to find correct selectors for character creation.
Opens the generator page and dumps relevant DOM elements.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(line_buffering=True)

CONFIG = json.loads(Path("config.json").read_text())
PROFILE_DIR = CONFIG["freepik_profile_dir"]
BRAVE_PATH = CONFIG["brave_path"]
GENERATOR_URL = "https://www.freepik.com/pikaso/ai-image-generator"


async def explore():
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

        print("Loading Freepik generator...")
        await page.goto(GENERATOR_URL, timeout=90000, wait_until="domcontentloaded")
        await asyncio.sleep(8)

        # Dismiss any modals
        for _ in range(3):
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.5)

        print("\n=== STEP 1: Find Reference/Character buttons in sidebar ===")
        # Look for anything related to "character", "reference", "style"
        for selector_desc, selector in [
            ("buttons with 'character' text (case-insensitive)", "button"),
            ("all buttons", "button"),
            ("links with character", "a"),
            ("divs with role=tab", "[role='tab']"),
            ("divs with role=button", "[role='button']"),
            ("any element with 'Character' text", "*"),
        ]:
            try:
                elements = page.locator(selector)
                count = await elements.count()
                if selector == "*":
                    # Too many — search by text
                    char_elements = page.locator("text=Character")
                    char_count = await char_elements.count()
                    print(f"\n  Elements matching 'text=Character': {char_count}")
                    for i in range(min(char_count, 10)):
                        el = char_elements.nth(i)
                        try:
                            tag = await el.evaluate("e => e.tagName")
                            classes = await el.evaluate("e => e.className")
                            inner = await el.evaluate("e => e.innerText?.substring(0, 80)")
                            visible = await el.is_visible()
                            print(f"    [{i}] <{tag}> class='{classes}' visible={visible} text='{inner}'")
                        except:
                            pass
                elif selector == "button":
                    print(f"\n  All buttons: {count}")
                    for i in range(min(count, 30)):
                        el = elements.nth(i)
                        try:
                            inner = await el.evaluate("e => e.innerText?.substring(0, 60)")
                            visible = await el.is_visible()
                            aria = await el.evaluate("e => e.getAttribute('aria-label') || ''")
                            testid = await el.evaluate("e => e.getAttribute('data-testid') || ''")
                            if inner.strip() or aria or testid:
                                print(f"    [{i}] visible={visible} text='{inner.strip()}' aria='{aria}' testid='{testid}'")
                        except:
                            pass
                else:
                    if count < 30:
                        print(f"\n  {selector_desc}: {count}")
                        for i in range(count):
                            el = elements.nth(i)
                            try:
                                inner = await el.evaluate("e => e.innerText?.substring(0, 60)")
                                visible = await el.is_visible()
                                print(f"    [{i}] visible={visible} text='{inner.strip()}'")
                            except:
                                pass
            except Exception as e:
                print(f"  Error with {selector_desc}: {e}")

        # Also look for the sidebar/panel structure
        print("\n=== STEP 2: Look for sidebar tabs ===")
        tabs = page.locator("[role='tab'], [role='tablist'] > *")
        tab_count = await tabs.count()
        print(f"  Tab elements: {tab_count}")
        for i in range(min(tab_count, 20)):
            el = tabs.nth(i)
            try:
                inner = await el.evaluate("e => e.innerText?.substring(0, 60)")
                visible = await el.is_visible()
                aria = await el.evaluate("e => e.getAttribute('aria-label') || e.getAttribute('aria-selected') || ''")
                print(f"    [{i}] visible={visible} aria='{aria}' text='{inner.strip()}'")
            except:
                pass

        # Look for "References" section
        print("\n=== STEP 3: Look for 'References' or 'Add' section ===")
        for text in ["References", "Add", "Style", "Character"]:
            els = page.get_by_text(text, exact=True)
            count = await els.count()
            print(f"  '{text}' (exact): {count} matches")
            for i in range(min(count, 5)):
                el = els.nth(i)
                try:
                    tag = await el.evaluate("e => e.tagName")
                    visible = await el.is_visible()
                    parent_html = await el.evaluate("e => e.parentElement?.outerHTML?.substring(0, 200)")
                    print(f"    [{i}] <{tag}> visible={visible}")
                    print(f"         parent: {parent_html}")
                except:
                    pass

        # Check for file inputs
        print("\n=== STEP 4: File inputs on page ===")
        file_inputs = page.locator("input[type='file']")
        fi_count = await file_inputs.count()
        print(f"  File inputs: {fi_count}")
        for i in range(fi_count):
            el = file_inputs.nth(i)
            try:
                html = await el.evaluate("e => e.outerHTML")
                print(f"    [{i}] {html}")
            except:
                pass

        # Take a screenshot
        await page.screenshot(path="/tmp/freepik_explore.png", full_page=False)
        print("\nScreenshot saved to /tmp/freepik_explore.png")

        # Now let's try clicking on something that looks like "Character" and see what happens
        print("\n=== STEP 5: Try to find and click Character tab ===")
        # Try various approaches
        for attempt_desc, locator in [
            ("get_by_role tab Character", page.get_by_role("tab", name="Character")),
            ("get_by_role button Character", page.get_by_role("button", name="Character")),
            ("text=Character exact", page.get_by_text("Character", exact=True)),
            ("data-testid with character", page.locator("[data-testid*='character']")),
            ("aria-label Character", page.locator("[aria-label*='Character']")),
        ]:
            try:
                count = await locator.count()
                if count > 0:
                    visible = await locator.first.is_visible()
                    print(f"  {attempt_desc}: found {count}, visible={visible}")
                    if visible:
                        # Click it!
                        await locator.first.click()
                        await asyncio.sleep(2)
                        print(f"    CLICKED! Taking screenshot...")
                        await page.screenshot(path="/tmp/freepik_after_character_click.png", full_page=False)
                        print("    Screenshot: /tmp/freepik_after_character_click.png")

                        # Now look for "New character" or "My Characters"
                        print("\n=== STEP 6: After clicking Character — look for New character / My Characters ===")
                        for text2 in ["New character", "My Characters", "My characters", "Create", "+ New"]:
                            els2 = page.get_by_text(text2)
                            c2 = await els2.count()
                            if c2 > 0:
                                v2 = await els2.first.is_visible()
                                print(f"    '{text2}': {c2} matches, visible={v2}")

                        # Click "New character" if found
                        new_char = page.get_by_text("New character")
                        if await new_char.count() > 0 and await new_char.first.is_visible():
                            await new_char.first.click()
                            await asyncio.sleep(2)
                            print("\n=== STEP 7: After clicking New character ===")
                            await page.screenshot(path="/tmp/freepik_new_character_dialog.png", full_page=False)
                            print("    Screenshot: /tmp/freepik_new_character_dialog.png")

                            # Explore the dialog
                            print("\n  File inputs in dialog:")
                            fi2 = page.locator("input[type='file']")
                            for j in range(await fi2.count()):
                                html = await fi2.nth(j).evaluate("e => e.outerHTML")
                                print(f"    [{j}] {html}")

                            print("\n  Text inputs in dialog:")
                            ti = page.locator("input[type='text'], input:not([type])")
                            for j in range(await ti.count()):
                                el = ti.nth(j)
                                try:
                                    html = await el.evaluate("e => e.outerHTML?.substring(0, 200)")
                                    visible = await el.is_visible()
                                    print(f"    [{j}] visible={visible} {html}")
                                except:
                                    pass

                            print("\n  Buttons in dialog:")
                            btns = page.locator("button")
                            for j in range(await btns.count()):
                                el = btns.nth(j)
                                try:
                                    inner = await el.evaluate("e => e.innerText?.substring(0, 60)")
                                    visible = await el.is_visible()
                                    if visible and inner.strip():
                                        print(f"    [{j}] '{inner.strip()}'")
                                except:
                                    pass

                            # Look for gender selector
                            print("\n  Select/dropdown elements:")
                            selects = page.locator("select, [role='listbox'], [role='combobox']")
                            for j in range(await selects.count()):
                                el = selects.nth(j)
                                try:
                                    html = await el.evaluate("e => e.outerHTML?.substring(0, 300)")
                                    visible = await el.is_visible()
                                    print(f"    [{j}] visible={visible} {html}")
                                except:
                                    pass

                        break
                else:
                    print(f"  {attempt_desc}: not found")
            except Exception as e:
                print(f"  {attempt_desc}: error — {e}")

        print("\nDone exploring! Check screenshots in /tmp/")
        await asyncio.sleep(3)
        await context.close()


asyncio.run(explore())
