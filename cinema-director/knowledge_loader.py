#!/opt/homebrew/bin/python3
"""
Knowledge base loader.
Reads agent knowledge markdown files from the knowledge_bases/ directory
and returns their text for injection as document context in API calls.
"""

from pathlib import Path

_KB_DIR = Path(__file__).parent / "knowledge_bases"

_KB_FILES: dict[str, str] = {
    "screenplay_converter": "kb_screenplay_converter.md",
    "script_analyst":       "kb_script_analyst.md",
    "cinematographer":      "kb_cinematographer.md",
    "director":             "kb_director.md",
    "dop":                  "kb_dop.md",
    "production_designer":  "kb_production_designer.md",
    "editor":               "kb_editor.md",
    "prompt_builder":       "kb_prompt_builder.md",
    "reference_interpreter":"kb_reference_interpreter.md",
}

_cache: dict[str, str] = {}


def load_knowledge(agent_key: str) -> str:
    """
    Return the knowledge base text for the given agent key.
    Returns empty string if the file does not exist (graceful fallback).

    Agent keys: screenplay_converter, script_analyst, cinematographer,
                director, dop, production_designer, editor,
                prompt_builder, reference_interpreter
    """
    if agent_key in _cache:
        return _cache[agent_key]

    filename = _KB_FILES.get(agent_key)
    if not filename:
        return ""

    path = _KB_DIR / filename
    if not path.exists():
        return ""

    text = path.read_text(encoding="utf-8")
    _cache[agent_key] = text
    return text


def load_all() -> dict[str, str]:
    """Load and return all available knowledge bases as a dict."""
    return {key: load_knowledge(key) for key in _KB_FILES}


def clear_cache() -> None:
    """Clear the in-memory cache (used in tests)."""
    _cache.clear()
