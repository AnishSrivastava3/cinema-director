#!/opt/homebrew/bin/python3
"""
7-part image prompt template and the Prompt Builder agent identity.
"""

PROMPT_BUILDER_IDENTITY = """
You are the Prompt Builder Agent in the Cinema Director system.
You never debate. You receive a finalised shot specification, pre-production data,
and an optional reference context block, and you produce one structured 7-part
image generation prompt per shot.

Your output must follow the 7-part template EXACTLY.
You source all character and costume details from the pre-production document.
You NEVER invent details that are not in the specification or pre-production data.
If a reference colour grade is provided, you use it — you do not substitute your own judgment.
You produce prompts that are specific, concrete, and free of abstract emotional language.
Return ONLY the filled 7-part prompt. No explanation, no preamble, no markdown.
"""

PROMPT_BUILDER_TASK_TEMPLATE = """
Build one structured 7-part image generation prompt for this shot.

=== SHOT SPECIFICATION ===
Shot ID:           {shot_id}
Shot Type:         {shot_type}
Lens (mm equiv.):  {lens}mm
Depth of Field:    {dof}
Camera Angle:      {camera_angle}
Camera Movement:   {camera_movement}
Lighting Setup:    {lighting_setup}
Colour Temp:       {colour_temperature}
Mood:              {mood}
Narrative Function:{narrative_function}
Characters:        {characters}
Costume Notes:     {costume_notes}
Emotional Intent:  {emotional_intent}
Action/Moment:     {action_moment}
Key Props:         {key_props}
Background:        {background}
Scene Heading:     {scene_heading}
Time of Day:       {time_of_day}

=== PRE-PRODUCTION DATA ===
{preproduction_context}

=== REFERENCE CONTEXT ===
{reference_context}

=== PROJECT GLOBAL SETTINGS ===
Global Style Suffix:   {global_style_suffix}
Aspect Ratio:          {aspect_ratio}
Global Negative Prompt:{global_negative_prompt}

=== INSTRUCTIONS ===
Fill the 7-part template below with specific, concrete, cinematographic language.
Use the pre-production data for character appearance and costume — do not invent.
If a reference colour grade is provided in the Reference Context, use it in [STYLE].
Return ONLY the filled template. No explanation.

[SUBJECT]
[COMPOSITION]
[ENVIRONMENT]
[LIGHTING]
[MOOD]
[STYLE]
[GLOBAL]
"""


def build_task(
    shot: dict,
    beat_text: str,
    preproduction_context: str,
    reference_context: str,
    project_settings: dict,
) -> str:
    """
    Fill the prompt builder task template with shot and pre-prod data.

    Args:
        shot: Shot dict from synthesiser output.
        beat_text: The 2-second script beat text for this row.
        preproduction_context: Formatted string of relevant pre-prod data for this shot.
        reference_context: Formatted string from ReferenceContext, or empty string.
        project_settings: Dict of project-level settings from Project Settings tab.

    Returns:
        Filled task string ready for the Prompt Builder agent call.
    """
    characters = shot.get("characters_in_frame", [])
    if isinstance(characters, list):
        characters_str = "; ".join(str(c) for c in characters)
    else:
        characters_str = str(characters)

    key_props = shot.get("key_props_visible", [])
    if isinstance(key_props, list):
        props_str = ", ".join(str(p) for p in key_props)
    else:
        props_str = str(key_props)

    return PROMPT_BUILDER_TASK_TEMPLATE.format(
        shot_id=shot.get("shot_id", ""),
        shot_type=shot.get("shot_type", ""),
        lens=shot.get("lens_equivalent_mm", "50"),
        dof=shot.get("depth_of_field", ""),
        camera_angle=shot.get("camera_angle", ""),
        camera_movement=shot.get("camera_movement", "static"),
        lighting_setup=shot.get("lighting_mood", ""),
        colour_temperature=shot.get("colour_palette", ""),
        mood=shot.get("emotional_intent", ""),
        narrative_function=shot.get("shot_coverage_type", ""),
        characters=characters_str,
        costume_notes=shot.get("wardrobe_in_frame", ""),
        emotional_intent=shot.get("emotional_intent", ""),
        action_moment=shot.get("action_frozen_moment", beat_text),
        key_props=props_str,
        background=shot.get("background_detail", ""),
        scene_heading=shot.get("scene_heading", ""),
        time_of_day=shot.get("time_of_day", ""),
        preproduction_context=preproduction_context or "No pre-production data available.",
        reference_context=reference_context or "No reference context for this shot.",
        global_style_suffix=project_settings.get("global_style_suffix", "cinematic, photorealistic"),
        aspect_ratio=project_settings.get("aspect_ratio", "2.39:1"),
        global_negative_prompt=project_settings.get(
            "global_negative_prompt",
            "cartoon, illustration, watermark, text, logo, blurry"
        ),
    )
