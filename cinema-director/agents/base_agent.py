#!/opt/homebrew/bin/python3
"""
Base agent caller for the cinema-director multi-agent system.
Provides both synchronous and asynchronous Claude API calls with retry logic.
"""

import asyncio
import time
import os
import anthropic

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MODEL = "claude-opus-4-6"
MAX_TOKENS = 8192
MAX_RETRIES = 3
BASE_BACKOFF = 2.0  # seconds; doubles on each retry


def _build_messages(
    persona: str, task: str, context: str, knowledge_doc: str
) -> list[dict]:
    """Construct the messages list for the API call."""
    parts: list[str] = []
    if knowledge_doc:
        parts.append(f"KNOWLEDGE BASE:\n{knowledge_doc}")
    if context:
        parts.append(f"CONTEXT:\n{context}")
    parts.append(f"TASK:\n{task}")
    user_content = "\n\n---\n\n".join(parts)
    return [{"role": "user", "content": user_content}]


def call_agent(persona: str, task: str, context: str = "", knowledge_doc: str = "") -> str:
    """
    Synchronous agent call using the Anthropic client.

    Args:
        persona: The system prompt defining the agent's expertise and role.
        task: The specific task or question for this agent.
        context: Optional additional context (previous rounds, scene data, etc.)
        knowledge_doc: Optional knowledge base text to inject as document context.

    Returns:
        The agent's response as a string.
    """
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    messages = _build_messages(persona, task, context, knowledge_doc)

    for attempt in range(MAX_RETRIES):
        try:
            response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                thinking={"type": "adaptive"},
                system=persona,
                messages=messages,
            )
            # Extract text from content blocks (skip thinking blocks)
            text_parts = []
            for block in response.content:
                if block.type == "text":
                    text_parts.append(block.text)
            return "\n".join(text_parts)

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                print(f"  [Rate limit] Waiting {wait_time:.1f}s before retry {attempt + 2}/{MAX_RETRIES}...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"Rate limit exceeded after {MAX_RETRIES} retries: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                print(f"  [API error {e.status_code}] Waiting {wait_time:.1f}s before retry {attempt + 2}/{MAX_RETRIES}...")
                time.sleep(wait_time)
            else:
                raise RuntimeError(f"API error after {attempt + 1} attempt(s): {e}") from e

    raise RuntimeError("call_agent exhausted all retries without success.")


async def call_agent_async(
    persona: str, task: str, context: str = "", knowledge_doc: str = ""
) -> str:
    """
    Asynchronous agent call using the AsyncAnthropic client.

    Args:
        persona: The system prompt defining the agent's expertise and role.
        task: The specific task or question for this agent.
        context: Optional additional context (previous rounds, scene data, etc.)
        knowledge_doc: Optional knowledge base text to inject as document context.

    Returns:
        The agent's response as a string.
    """
    client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    messages = _build_messages(persona, task, context, knowledge_doc)

    for attempt in range(MAX_RETRIES):
        try:
            response = await client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                thinking={"type": "adaptive"},
                system=persona,
                messages=messages,
            )
            # Extract text from content blocks (skip thinking blocks)
            text_parts = []
            for block in response.content:
                if block.type == "text":
                    text_parts.append(block.text)
            return "\n".join(text_parts)

        except anthropic.RateLimitError as e:
            if attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                print(f"  [Rate limit async] Waiting {wait_time:.1f}s before retry {attempt + 2}/{MAX_RETRIES}...")
                await asyncio.sleep(wait_time)
            else:
                raise RuntimeError(f"Rate limit exceeded after {MAX_RETRIES} retries: {e}") from e

        except anthropic.APIStatusError as e:
            if e.status_code >= 500 and attempt < MAX_RETRIES - 1:
                wait_time = BASE_BACKOFF * (2 ** attempt)
                print(f"  [API error {e.status_code} async] Waiting {wait_time:.1f}s before retry {attempt + 2}/{MAX_RETRIES}...")
                await asyncio.sleep(wait_time)
            else:
                raise RuntimeError(f"API error after {attempt + 1} attempt(s): {e}") from e

    raise RuntimeError("call_agent_async exhausted all retries without success.")
