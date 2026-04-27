#!/opt/homebrew/bin/python3
"""
Three-round debate orchestrator for the cinema-director multi-agent system.
All 6 agents run IN PARALLEL each round using asyncio.gather() and AsyncAnthropic.
"""

import asyncio
from typing import Optional

from agents.base_agent import call_agent_async
from engine.script_parser import Scene, scenes_to_context_string
from prompts.knowledge_bases import AGENT_PERSONAS, AGENT_NAMES


# ---------------------------------------------------------------------------
# Round task builders
# ---------------------------------------------------------------------------

def _build_round1_task(scenes_context: str) -> str:
    return f"""ROUND 1 — INDEPENDENT SHOT PROPOSAL

You are receiving the parsed script scenes below. No other agent has shared their analysis yet.
Propose shots for EVERY scene from your specific domain perspective.

For each scene, propose the shots you believe are essential. For each shot specify:
- Scene number and shot description
- Shot type (e.g., CLOSE-UP, MEDIUM SHOT, WIDE SHOT, INSERT, POV, etc.)
- Your domain-specific justification (draw on your expertise and knowledge base)
- Any constraints or requirements you are placing on this shot

Be specific and authoritative. Use the technical vocabulary of your discipline.
This is your independent analysis — no compromise yet.

{scenes_context}"""


def _build_round2_task(scenes_context: str, round1_outputs: dict[str, str], agent_name: str) -> str:
    other_agents_section = "\n\n".join([
        f"--- {name} (Round 1) ---\n{output}"
        for name, output in round1_outputs.items()
        if name != agent_name
    ])

    return f"""ROUND 2 — CROSS-CRITIQUE

You have now received all other agents' Round 1 shot proposals. You must:

1. AGREE: Cite specific shots from other agents that you endorse (cite by agent name and shot).
   Explain why the shot is cinematically sound from your domain perspective.

2. CHALLENGE: Cite specific proposals you oppose (cite agent name + specific shot + your reason).
   Be precise — vague objections are not acceptable. Your challenge must be technically grounded.

3. REFINE: Update your own Round 1 proposals in light of constraints or insights raised by others.
   If the Production Designer has imposed spatial constraints, honor them. If the Script Analyst
   has identified a narrative beat you missed, integrate it. If the Editor has flagged a coverage
   gap, address it.

Format your response clearly with three labeled sections: AGREEMENTS, CHALLENGES, REFINED PROPOSALS.

ORIGINAL SCENES:
{scenes_context}

YOUR ROUND 1 PROPOSALS (for reference — refine these):
{round1_outputs.get(agent_name, '[Your Round 1 output]')}

OTHER AGENTS' ROUND 1 PROPOSALS:
{other_agents_section}"""


def _build_round3_task(
    scenes_context: str,
    round1_outputs: dict[str, str],
    round2_outputs: dict[str, str],
    agent_name: str,
) -> str:
    all_round2 = "\n\n".join([
        f"--- {name} (Round 2) ---\n{output}"
        for name, output in round2_outputs.items()
        if name != agent_name
    ])

    my_round2 = round2_outputs.get(agent_name, "[Your Round 2 output]")

    return f"""ROUND 3 — DEFEND AND CONCEDE

This is the final round. You have received all agents' Round 2 critiques and refinements.

You must now:

1. DEFEND: For each challenge made against your proposals in Round 2, either defend your position
   with stronger evidence and reasoning, OR acknowledge the critique as valid.

2. CONCEDE: Where another agent's argument in Round 2 is technically stronger or dramatically
   more compelling than your position, explicitly concede. Name the agent and the specific point.
   Concession is not weakness — it is the mark of a professional who serves the film, not their ego.

3. FINAL SHOT PROPOSALS: Produce your FINAL proposed shot list for all scenes, incorporating:
   - Positions you successfully defended
   - Concessions you've made
   - Compromise shots that honor multiple agents' valid concerns

Label sections clearly: DEFENSES, CONCESSIONS, FINAL SHOT PROPOSALS.

Your Final Shot Proposals should be the most complete and detailed version yet — specific enough
for the synthesis Chair to assemble the definitive shot list.

ORIGINAL SCENES:
{scenes_context}

YOUR ROUND 2 OUTPUT:
{my_round2}

ALL OTHER AGENTS' ROUND 2 OUTPUTS:
{all_round2}"""


# ---------------------------------------------------------------------------
# Core parallel runner
# ---------------------------------------------------------------------------

async def _run_round_parallel(
    personas: dict[str, str],
    tasks: dict[str, str],
    verbose: bool = False,
    round_label: str = "",
) -> dict[str, str]:
    """
    Run all agents in parallel for a single debate round.
    Returns dict mapping agent_name -> response string.
    """
    if verbose:
        print(f"  [Debate] Launching {len(personas)} agents in parallel for {round_label}...")

    async def run_one(agent_name: str, persona: str, task: str) -> tuple[str, str]:
        if verbose:
            print(f"    -> {agent_name} starting...")
        result = await call_agent_async(persona, task)
        if verbose:
            print(f"    <- {agent_name} complete ({len(result)} chars)")
        return agent_name, result

    coros = [
        run_one(name, personas[name], tasks[name])
        for name in AGENT_NAMES
        if name in tasks
    ]

    results = await asyncio.gather(*coros, return_exceptions=True)

    outputs: dict[str, str] = {}
    for result in results:
        if isinstance(result, Exception):
            raise RuntimeError(f"Agent failed during {round_label}: {result}") from result
        agent_name, response = result
        outputs[agent_name] = response

    return outputs


# ---------------------------------------------------------------------------
# Public debate runner
# ---------------------------------------------------------------------------

async def run_debate(
    scenes: list[Scene],
    num_rounds: int = 3,
    verbose: bool = False,
) -> list[dict[str, str]]:
    """
    Run the full multi-round debate between all 6 agents.

    Args:
        scenes: Parsed Scene objects from script_parser.
        num_rounds: Number of debate rounds (1–5; rounds beyond 3 repeat the Round 3 pattern).
        verbose: Print progress to stdout.

    Returns:
        List of round outputs, each a dict mapping agent_name -> response string.
        Index 0 = Round 1, Index 1 = Round 2, Index 2 = Round 3, etc.
    """
    scenes_context = scenes_to_context_string(scenes)
    all_rounds: list[dict[str, str]] = []

    # -----------------------------------------------------------------------
    # Round 1: Independent proposals
    # -----------------------------------------------------------------------
    if verbose:
        print("\n[Debate] === ROUND 1: Independent Shot Proposals ===")

    round1_tasks = {
        name: _build_round1_task(scenes_context)
        for name in AGENT_NAMES
    }

    round1_outputs = await _run_round_parallel(
        AGENT_PERSONAS, round1_tasks, verbose=verbose, round_label="Round 1"
    )
    all_rounds.append(round1_outputs)

    if num_rounds < 2:
        return all_rounds

    # -----------------------------------------------------------------------
    # Round 2: Cross-critique
    # -----------------------------------------------------------------------
    if verbose:
        print("\n[Debate] === ROUND 2: Cross-Critique ===")

    round2_tasks = {
        name: _build_round2_task(scenes_context, round1_outputs, name)
        for name in AGENT_NAMES
    }

    round2_outputs = await _run_round_parallel(
        AGENT_PERSONAS, round2_tasks, verbose=verbose, round_label="Round 2"
    )
    all_rounds.append(round2_outputs)

    if num_rounds < 3:
        return all_rounds

    # -----------------------------------------------------------------------
    # Round 3: Defend / Concede / Final proposals
    # -----------------------------------------------------------------------
    if verbose:
        print("\n[Debate] === ROUND 3: Defend and Concede ===")

    round3_tasks = {
        name: _build_round3_task(scenes_context, round1_outputs, round2_outputs, name)
        for name in AGENT_NAMES
    }

    round3_outputs = await _run_round_parallel(
        AGENT_PERSONAS, round3_tasks, verbose=verbose, round_label="Round 3"
    )
    all_rounds.append(round3_outputs)

    # -----------------------------------------------------------------------
    # Additional rounds (4+): Extended refinement if requested
    # -----------------------------------------------------------------------
    for extra_round_idx in range(3, num_rounds):
        round_label = f"Round {extra_round_idx + 1}"
        if verbose:
            print(f"\n[Debate] === {round_label.upper()}: Extended Refinement ===")

        prev_round = all_rounds[-1]
        prev_round_context = "\n\n".join([
            f"--- {name} ({round_label} prev) ---\n{output}"
            for name, output in prev_round.items()
        ])

        extra_tasks = {
            name: f"""EXTENDED REFINEMENT ROUND {extra_round_idx + 1}

All agents have now completed {extra_round_idx} rounds of debate.
Review the most recent round outputs below and produce further refined final proposals.
Focus on unresolved conflicts and remaining coverage gaps.

SCENES:
{scenes_context}

PREVIOUS ROUND OUTPUTS:
{prev_round_context}

Produce: UNRESOLVED ISSUES, FURTHER REFINEMENTS, UPDATED FINAL SHOT LIST"""
            for name in AGENT_NAMES
        }

        extra_outputs = await _run_round_parallel(
            AGENT_PERSONAS, extra_tasks, verbose=verbose, round_label=round_label
        )
        all_rounds.append(extra_outputs)

    return all_rounds


def format_debate_for_synthesis(
    scenes: list[Scene],
    all_rounds: list[dict[str, str]],
) -> str:
    """
    Format all debate rounds into a comprehensive context string for the synthesis Chair.
    """
    scenes_context = scenes_to_context_string(scenes)

    parts = [f"ORIGINAL PARSED SCENES:\n{scenes_context}\n"]

    for round_idx, round_outputs in enumerate(all_rounds):
        round_num = round_idx + 1
        parts.append(f"\n{'='*60}\nDEBATE ROUND {round_num}\n{'='*60}\n")
        for agent_name in AGENT_NAMES:
            if agent_name in round_outputs:
                parts.append(f"\n--- {agent_name} (Round {round_num}) ---\n")
                parts.append(round_outputs[agent_name])
                parts.append("\n")

    return "\n".join(parts)
