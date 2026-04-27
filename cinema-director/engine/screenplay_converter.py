#!/opt/homebrew/bin/python3
"""
Screenplay Converter — Agent 0.
Converts a raw script (any format: Pocket FM, prose, stage play, partial screenplay)
into a properly formatted WGA-standard screenplay.
"""

import os
import time
import anthropic

from knowledge_loader import load_knowledge

MODEL = "claude-opus-4-6"
MAX_RETRIES = 3
BASE_BACKOFF = 2.0

CONVERTER_IDENTITY = """
You are the Screenplay Conversion Agent. Your sole function is to reformat a raw script
document into a properly structured WGA-standard screenplay.

You are a specialist in recognising and converting:
- Pocket FM / audio drama format (scene headings in brackets, PS1/PS2 narration sections)
- Prose / novel format (narrative paragraphs with embedded dialogue)
- Stage play format (character name followed by colon)
- Partially formatted screenplays (inconsistent sluglines, missing elements)

OUTPUT RULES:
1. Return ONLY the formatted screenplay text — no explanation, no preamble, no markdown.
2. Preserve ALL story content — do not cut, compress, add, or invent anything.
3. Convert scene headings to: INT./EXT. LOCATION NAME — TIME
4. Convert PS/narration sections to: NARRATOR (V.O.) dialogue blocks.
5. Extract all dialogue from prose and format as standard screenplay dialogue blocks.
6. Introduce every character in ALL CAPS on first appearance within an action line.
7. Number scenes sequentially: omit scene numbers in output (they will be added by the parser).
8. Use present tense, active voice for all action lines.
"""


def convert_to_screenplay(raw_text: str, verbose: bool = False) -> str:
    """
    Convert raw script text into a properly formatted screenplay.

    Args:
        raw_text: The raw script in any format.
        verbose: Print progress to stdout.

    Returns:
        Formatted screenplay text as a string.
    """
    kb = load_knowledge("screenplay_converter")
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    context = f"KNOWLEDGE BASE — FORMAT RULES:\n{kb}" if kb else ""
    task = f"""Convert the following raw script into a properly formatted WGA-standard screenplay.

Return ONLY the formatted screenplay text. No explanation, no preamble, no markdown fences.

RAW SCRIPT:
{raw_text}"""

    if context:
        user_content = f"{context}\n\n---\n\n{task}"
    else:
        user_content = task

    if verbose:
        print("  [Screenplay Converter] Converting raw script to screenplay format...")

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=8192,
                thinking={"type": "adaptive"},
                system=CONVERTER_IDENTITY,
                messages=[{"role": "user", "content": user_content}],
            )

            text_parts = [
                block.text for block in response.content if block.type == "text"
            ]
            result = "\n".join(text_parts).strip()

            if verbose:
                print(
                    f"  [Screenplay Converter] Conversion complete: "
                    f"{len(result):,} chars from {len(raw_text):,} chars."
                )
            return result

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Screenplay Converter] Rate limit — waiting {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise RuntimeError(f"Rate limit exceeded after {MAX_RETRIES} retries: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait = BASE_BACKOFF * (2 ** attempt)
                if verbose:
                    print(f"  [Screenplay Converter] API error {e.status_code} — waiting {wait:.1f}s...")
                time.sleep(wait)
            else:
                raise RuntimeError(f"API error: {e}") from e

    raise RuntimeError("screenplay_converter exhausted all retries.")
