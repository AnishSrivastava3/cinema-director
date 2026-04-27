#!/opt/homebrew/bin/python3
"""
Cinema Director Multi-Agent Shot Division System
CLI entry point — supports 5 run modes.

Run Modes:
  full       — Full pipeline: script → screenplay → parse → pre-prod → debate →
               synthesise → time → map → refs → prompts → write sheet.
               Does NOT generate images; awaits human approval (Col S).

  debate     — Debate + synthesis only. No sheet, no images.
               Useful for fast creative iteration.

  update     — Rebuild prompts from existing shot list + current pre-prod data.
               Use after editing the pre-production sheet.

  regenerate — Detect changed rows → rebuild Col O → regenerate images for
               rows that already have an image (Col Q non-empty).

  generate   — Generate images for approved rows (Col S = TRUE) with empty Col Q.
               Safe to run multiple times.

Usage:
  python main.py --mode full       --script story.txt --preproduction-sheet-id SHEET_ID --shot-division-sheet-id SHEET_ID
  python main.py --mode debate     --script story.txt
  python main.py --mode update     --script story.txt --preproduction-sheet-id SHEET_ID --shot-division-sheet-id SHEET_ID
  python main.py --mode regenerate --script story.txt --preproduction-sheet-id SHEET_ID --shot-division-sheet-id SHEET_ID
  python main.py --mode generate   --shot-division-sheet-id SHEET_ID
"""

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

# Load .env if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv optional; export ANTHROPIC_API_KEY directly


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="cinema-director",
        description="Multi-agent cinema shot division system using Claude.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Full pipeline (all steps, write to Google Sheet):
  python main.py --mode full --script story.txt \\
      --preproduction-sheet-id YOUR_ID --shot-division-sheet-id YOUR_ID

  # Debate only (no sheet required, good for testing):
  python main.py --mode debate --script story.txt --rounds 2 --verbose

  # Rebuild prompts after editing pre-production sheet:
  python main.py --mode update --script story.txt \\
      --preproduction-sheet-id YOUR_ID --shot-division-sheet-id YOUR_ID

  # Detect and regenerate changed rows:
  python main.py --mode regenerate --script story.txt \\
      --preproduction-sheet-id YOUR_ID --shot-division-sheet-id YOUR_ID

  # Generate images for approved rows (trigger after human review):
  python main.py --mode generate --shot-division-sheet-id YOUR_ID
        """,
    )

    parser.add_argument(
        "--mode",
        required=True,
        choices=["full", "debate", "update", "regenerate", "generate"],
        help="Pipeline run mode (see module docstring for details).",
    )
    parser.add_argument(
        "--script",
        default=None,
        help="Path to the script file (.txt, .pdf, .docx, or any plain text). Required for: full, debate, update, regenerate.",
    )
    parser.add_argument(
        "--preproduction-sheet-id",
        default=None,
        dest="preproduction_sheet_id",
        help="Google Sheet ID for the pre-production document. Required for: full, update, regenerate.",
    )
    parser.add_argument(
        "--shot-division-sheet-id",
        default=None,
        dest="shot_division_sheet_id",
        help="Google Sheet ID for the shot division sheet. Required for: full, update, regenerate, generate.",
    )
    parser.add_argument(
        "--output",
        default="output/",
        help="Output directory for shot_division.json and .md files. Default: output/",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=3,
        choices=range(1, 6),
        metavar="ROUNDS",
        help="Number of debate rounds (1–5). Default: 3. Used by: full, debate.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print agent outputs and detailed progress during execution.",
    )

    return parser.parse_args()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_environment() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ERROR: ANTHROPIC_API_KEY environment variable is not set.")
        print("  Set it with: export ANTHROPIC_API_KEY=your_key_here")
        print("  Or create a .env file from .env.example")
        sys.exit(1)


def validate_args(args: argparse.Namespace) -> None:
    """Validate that required arguments are present for the chosen mode."""
    needs_script = args.mode in ("full", "debate", "update", "regenerate")
    needs_preprod = args.mode in ("full", "update", "regenerate")
    needs_shot_sheet = args.mode in ("full", "update", "regenerate", "generate")

    if needs_script and not args.script:
        print(f"ERROR: --script is required for --mode {args.mode}")
        sys.exit(1)

    if needs_script and args.script and not Path(args.script).exists():
        print(f"ERROR: Script file not found: {args.script}")
        sys.exit(1)

    if needs_preprod and not args.preproduction_sheet_id:
        # Allow missing sheet ID in mock mode
        mock = os.environ.get("USE_MOCK_SHEETS", "true").lower() in ("true", "1", "yes")
        if not mock:
            print(f"ERROR: --preproduction-sheet-id is required for --mode {args.mode}")
            print("  Set USE_MOCK_SHEETS=true in .env to run without Google credentials.")
            sys.exit(1)
        setattr(args, "preproduction_sheet_id", "MOCK_PREPROD_SHEET")

    if needs_shot_sheet and not args.shot_division_sheet_id:
        mock = os.environ.get("USE_MOCK_SHEETS", "true").lower() in ("true", "1", "yes")
        if not mock:
            print(f"ERROR: --shot-division-sheet-id is required for --mode {args.mode}")
            print("  Set USE_MOCK_SHEETS=true in .env to run without Google credentials.")
            sys.exit(1)
        setattr(args, "shot_division_sheet_id", "MOCK_SHOT_DIVISION_SHEET")


# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------

def print_banner(args: argparse.Namespace) -> None:
    print()
    print("=" * 60)
    print("  CINEMA DIRECTOR — Multi-Agent Shot Division System")
    print("=" * 60)
    print(f"  Mode:    {args.mode.upper()}")
    if args.script:
        print(f"  Script:  {args.script}")
    if args.preproduction_sheet_id:
        print(f"  Pre-Prod Sheet: {args.preproduction_sheet_id}")
    if args.shot_division_sheet_id:
        print(f"  Shot Div Sheet: {args.shot_division_sheet_id}")
    if args.mode in ("full", "debate"):
        print(f"  Rounds:  {args.rounds}")
    print(f"  Output:  {args.output}")
    print(f"  Verbose: {args.verbose}")
    print(f"  Model:   claude-opus-4-6 (all agents)")
    mock_sheets = os.environ.get("USE_MOCK_SHEETS", "true").lower() in ("true", "1", "yes")
    mock_images = os.environ.get("USE_MOCK_IMAGES", "true").lower() in ("true", "1", "yes")
    if mock_sheets:
        print("  [MOCK] Google Sheets — writing to local JSON")
    if mock_images:
        print("  [MOCK] Image generation — returning placeholder URLs")
    print("=" * 60)
    print()


# ---------------------------------------------------------------------------
# Mode handlers
# ---------------------------------------------------------------------------

async def handle_full(args: argparse.Namespace) -> None:
    from engine.pipeline import run_full

    t_start = time.time()
    rows = await run_full(
        script_path=args.script,
        preproduction_sheet_id=args.preproduction_sheet_id,
        shot_division_sheet_id=args.shot_division_sheet_id,
        output_dir=args.output,
        rounds=args.rounds,
        verbose=args.verbose,
    )
    elapsed = time.time() - t_start

    print()
    print("=" * 60)
    print("  COMPLETE — Full Pipeline")
    print("=" * 60)
    print(f"  Rows written:  {len(rows)}")
    print(f"  Total time:    {elapsed:.1f}s")
    print(f"  Output dir:    {args.output}")
    print()
    print("  Next step: review Col S (Approved) in your Shot Division Sheet,")
    print("  then run:  python main.py --mode generate --shot-division-sheet-id YOUR_ID")
    print("=" * 60)
    print()


async def handle_debate(args: argparse.Namespace) -> None:
    from engine.pipeline import run_debate_only

    t_start = time.time()
    debate_result = await run_debate_only(
        script_path=args.script,
        output_dir=args.output,
        rounds=args.rounds,
        verbose=args.verbose,
    )
    elapsed = time.time() - t_start
    shot_list: list[dict] = list(debate_result[0])
    scenes = debate_result[1]

    print()
    print("=" * 60)
    print("  COMPLETE — Debate + Synthesis")
    print("=" * 60)
    print(f"  Scenes debated:  {len(scenes)}")
    print(f"  Shots generated: {len(shot_list)}")
    print(f"  Total time:      {elapsed:.1f}s")
    print(f"  Output dir:      {args.output}")
    print("=" * 60)

    if args.verbose and shot_list:
        print()
        print("  Shot Overview:")
        for shot in shot_list[:10]:  # type: ignore[misc]
            print(f"    {shot.get('shot_id', '?')} — {shot.get('shot_type', '?')} | {shot.get('scene_heading', '')[:50]}")
        if len(shot_list) > 10:
            print(f"    ... and {len(shot_list) - 10} more shots")
    print()


def handle_update(args: argparse.Namespace) -> None:
    from engine.pipeline import run_update

    t_start = time.time()
    rows = run_update(
        script_path=args.script,
        preproduction_sheet_id=args.preproduction_sheet_id,
        shot_division_sheet_id=args.shot_division_sheet_id,
        output_dir=args.output,
        verbose=args.verbose,
    )
    elapsed = time.time() - t_start

    print()
    print("=" * 60)
    print("  COMPLETE — Update Prompts")
    print("=" * 60)
    print(f"  Rows rebuilt:  {len(rows)}")
    print(f"  Total time:    {elapsed:.1f}s")
    print("=" * 60)
    print()


def handle_regenerate(args: argparse.Namespace) -> None:
    from engine.pipeline import run_regenerate

    t_start = time.time()
    rows = run_regenerate(
        script_path=args.script,
        preproduction_sheet_id=args.preproduction_sheet_id,
        shot_division_sheet_id=args.shot_division_sheet_id,
        verbose=args.verbose,
    )
    elapsed = time.time() - t_start

    print()
    print("=" * 60)
    print("  COMPLETE — Regenerate Changed Rows")
    print("=" * 60)
    print(f"  Total rows:    {len(rows)}")
    print(f"  Total time:    {elapsed:.1f}s")
    print("=" * 60)
    print()


def handle_generate(args: argparse.Namespace) -> None:
    from engine.pipeline import run_generate

    t_start = time.time()
    count = run_generate(
        shot_division_sheet_id=args.shot_division_sheet_id,
        verbose=args.verbose,
    )
    elapsed = time.time() - t_start

    print()
    print("=" * 60)
    print("  COMPLETE — Image Generation")
    print("=" * 60)
    print(f"  Images created: {count}")
    print(f"  Total time:     {elapsed:.1f}s")
    if count == 0:
        print()
        print("  No images generated. Check that:")
        print("    • Col S (Approved) = TRUE for at least one row")
        print("    • Col Q (Drive Image Link) is empty for those rows")
    print("=" * 60)
    print()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main_async(args: argparse.Namespace) -> None:
    if args.mode == "full":
        await handle_full(args)
    elif args.mode == "debate":
        await handle_debate(args)
    elif args.mode == "update":
        handle_update(args)
    elif args.mode == "regenerate":
        handle_regenerate(args)
    elif args.mode == "generate":
        handle_generate(args)


def main() -> None:
    args = parse_args()
    validate_environment()
    validate_args(args)
    print_banner(args)

    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n\nInterrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\nERROR: {e}")
        if args.verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
