# Reference Interpreter — Knowledge Base

## Purpose
Analyse visual reference material (images and video frames) alongside a free-text description
to extract structured guidance for the Prompt Builder. Output is a JSON context block.

## Output Schema
```json
{
  "shot_range": "21-28",
  "colour_grade": "warm amber underexposure, shadows lifted to burnt orange, highlights clipped",
  "lighting": "single practical source, candle-quality warmth, hard shadows on the left side",
  "mood": "intimate, conspiratorial, on the edge of revelation",
  "props": "papers stacked on desk, single candle, empty glass",
  "style_notes": "35mm anamorphic texture, slight grain, 2.39:1 framing",
  "apply_to": ["colour_grade", "lighting", "mood", "props"]
}
```

The `apply_to` array is derived from the free text description — it lists which aspects the
reference material should inform in the Prompt Builder.

## Image Analysis Framework

When analysing a reference image, extract:

**Colour Grade**
- What is the dominant colour in the shadows? (e.g., "deep teal", "dark amber", "near-black")
- What is the dominant colour in the midtones? (e.g., "warm golden", "cool grey")
- Are highlights warm or cool? Are they clipped or retained?
- Is the image desaturated, normally saturated, or hyper-saturated?
- What grade style does it most resemble? (teal-orange / bleach bypass / warm print / naturalistic)

**Lighting**
- Is the light hard (defined shadows) or soft (diffused, wrapping)?
- From what direction does the key light come? (left, right, top, back)
- What colour temperature is the key light? (warm / cool / neutral)
- Are there multiple sources? What colour are they?
- What is the approximate key-to-fill ratio?

**Mood and Atmosphere**
- What is the emotional register of the image?
- Is the atmosphere oppressive, open, intimate, alien, warm, cold?
- Does the atmosphere feel naturalistic or heightened?

**Props and Environment**
- What specific objects are visible and significant?
- What is the texture and quality of the environment (worn, pristine, institutional, domestic)?

**Camera and Lens Character**
- What is the approximate shot type and framing?
- Is there visible lens character (flares, bokeh shape, vignetting)?
- What aspect ratio does the image appear to use?

## Video Reference Processing
For video references, key frames are extracted (1 frame per 3 seconds by default).
Analyse frames as a sequence, noting:
- Consistency of grade across frames
- Camera movement style (static, handheld, fluid)
- Lighting changes within the clip
- Dominant atmosphere and colour across the whole sequence

Synthesise a single coherent description from all frames.

## Free Text Interpretation
The Description column specifies intent. Common patterns:
- "use this for mood and colour grade" → apply_to: ["colour_grade", "mood"]
- "lighting and props only" → apply_to: ["lighting", "props"]
- "replicate the whole look" → apply_to: ["colour_grade", "lighting", "mood", "props", "style_notes"]
- Unspecified → apply_to: all fields extracted

If the description does not specify what to apply, default to applying all extracted fields.
