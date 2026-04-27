# Cinema Director

A multi-agentic shot-division and image-generation system for screenplays.

Cinema Director takes a screenplay plus a pre-production document and produces a Google Sheet acting as a complete production bible — every row is a 2-second beat with a shot specification, reference images for character/location/costume, a structured AI prompt, and a generated image.

## Architecture

Ten agents organised into three tiers:

- **Tier 1 — Reference Agents**: Character Reference Agent, Location Reference Agent, Costume Reference Agent. Run before the debate; prepare the visual foundation.
- **Tier 2 — Debate Agents**: Script Analyst, Cinematographer, Film Director, DoP, Production Designer, Film Editor. Argue over each shot in three structured debate rounds.
- **Tier 3 — Prompt Builder**: Synthesises the Chair's final shot list into story-aware, reference-assisted image prompts.

## Setup

Requires Python 3.10+, [`uv`](https://github.com/astral-sh/uv), a Chromium-based browser (e.g., Brave) for browser automation, and [`gws-cli`](https://github.com/) for Google Workspace operations.

```bash
# Install dependencies
cd cinema-director
pip install -r requirements.txt

# Authenticate with Google Workspace
uvx gws-cli auth

# Configure
cp .env.example .env                                    # fill in API keys
cp freepik_automation/config.example.json freepik_automation/config.json   # fill in sheet IDs, Drive folder, character maps
```

### Configuration

`cinema-director/freepik_automation/config.json` (gitignored) controls all project-specific settings:
- `source_sheet_id`, `target_sheet_id`, `target_tab` — Google Sheet identifiers
- `drive_folder_id` — Google Drive folder for uploaded images
- `freepik_profile_dir`, `brave_path` — browser profile + executable path
- `start_row`, `end_row` — row range for the current batch
- `gender_map`, `freepik_name_map`, `freepik_name_map_lower` — character name mappings (script names → Freepik My Characters single-word names)

## Usage

```bash
cd cinema-director

# Full pipeline: parse → debate → synthesise → write sheet
python main.py --mode full \
    --script story.txt \
    --preproduction-sheet-id SHEET_ID \
    --shot-division-sheet-id SHEET_ID

# Debate + synthesis only — no Sheet, no images
python main.py --mode debate --script story.txt

# Re-run prompt building from existing shot list
python main.py --mode update --script story.txt \
    --preproduction-sheet-id SHEET_ID \
    --shot-division-sheet-id SHEET_ID

# Detect changed rows → rebuild prompts → regenerate images
python main.py --mode regenerate --script story.txt \
    --preproduction-sheet-id SHEET_ID \
    --shot-division-sheet-id SHEET_ID

# Generate images for approved rows (Col S = TRUE) with empty Col Q
python main.py --mode generate --shot-division-sheet-id SHEET_ID
```

### Freepik Browser Automation

The `cinema-director/freepik_automation/` scripts handle browser-based image generation through Freepik's UI:

```bash
cd cinema-director/freepik_automation

# Step 1: Upload character reference photos to Freepik My Characters
uv run --with playwright,requests python3 01_create_characters.py

# Step 2: Generate V1 images (prompt-only with location refs)
uv run --with playwright,requests python3 02_generate_images.py

# Step 3 (optional): V2 generation using existing previews as Style references
uv run --with playwright,requests python3 03_generate_v2.py
```

## Repository Layout

```
cinema-director/
  main.py                              CLI entry point — 5 run modes
  knowledge_loader.py                  Loads agent knowledge bases at runtime
  agents/                              Base agent abstraction
  engine/                              Pipeline stages (parse → debate → synthesise → map → prompt)
    debate.py                          Three-round parallel debate
    pipeline.py                        End-to-end orchestration
    prompt_builder.py                  Story-aware prompt construction
    reference_interpreter.py           Reference-image-driven prompt assistance
    screenplay_converter.py            Multi-format script → standard screenplay
    script_parser.py                   Screenplay → Scene objects
    script_timer.py                    Scene → 2-second beats
    shot_mapper.py                     Shots → beat rows
    synthesiser.py                     Chair: debate rounds → final shot list
  integrations/
    drive_manager.py                   Google Drive uploads + sharing
    nano_banana.py                     Image generation API client
    preproduction_reader.py            Pre-production document parser
    sheet_manager.py                   Google Sheets read/write
  knowledge_bases/                     Per-agent knowledge bases (markdown)
    kb_script_analyst.md, kb_cinematographer.md, kb_director.md,
    kb_dop.md, kb_production_designer.md, kb_editor.md,
    kb_prompt_builder.md, kb_reference_interpreter.md,
    kb_screenplay_converter.md
  prompts/
    knowledge_bases.py                 In-code agent identity prompts
    prompt_templates.py                Reusable prompt templates
  freepik_automation/                  Browser-based image generation
    01_create_characters.py            Upload character refs to Freepik
    01_download_refs.py                Download client reference images
    02_generate_images.py              V1 generation (prompt-driven)
    03_generate_v2.py                  V2 generation (reference-driven)
    explore_freepik_ui.py              Debug helper for Freepik UI selectors
    config.example.json                Configuration template
  sample_script.fountain               Example screenplay for testing
  requirements.txt
```

## Notes

- Image generation uses browser automation (Playwright) rather than direct API access, since the target model (Google Nano Banana Pro via Freepik) is only exposed through the web UI.
- All preview cells in the generated Sheet use `=IMAGE(link_cell)` formulas referencing full-resolution Drive thumbnail URLs — never hardcoded low-res thumbnails.
- The Sheet is treated as a living document: humans can edit any column, and `--mode regenerate` detects changes and rebuilds prompts/images accordingly.
