# Prompt Builder — Knowledge Base

## The 7-Part Template

Every prompt MUST follow this structure, in this order:

```
[SUBJECT]      {character name} — {costume from pre-prod doc} — {physical action at this beat}
[COMPOSITION]  {shot type} — {lens focal length} — {aperture/DOF description}
[ENVIRONMENT]  {location name} — {set details} — {INT/EXT} — {time of day}
[LIGHTING]     {named light source} — {quality: hard/soft} — {colour temperature} — {motivation}
[MOOD]         {emotional register of this specific frame}
[STYLE]        {film stock or digital look} — {colour grade} — {aspect ratio}
[GLOBAL]       {project-level suffix from Project Settings — applied to every image}
```

## Token Priority Rules
1. Most important tokens FIRST — AI models weight earlier tokens more heavily
2. SUBJECT always first — the subject of the image must be unambiguous
3. Concrete nouns and adjectives only — no abstract emotional language
4. Specificity beats generality: "olive drab field jacket, three-quarter open, collar up, scuffed tactical boots" > "military clothing"
5. Avoid contradictions — "soft diffused light" and "harsh hard shadows" cannot apply to the same subject simultaneously

## Costume and Character Rules
- ALWAYS source costume from the pre-production document
- NEVER invent costume details not specified in the pre-production document
- If a costume detail is unknown, describe only what IS known
- Character physical description: age-appropriate, key features from character canvas

## Cinematographic Vocabulary for AI Generation

**Shot Types:** cinematic close-up, medium shot, wide establishing shot, extreme close-up, over-the-shoulder shot, POV shot

**Lens Character:**
- "35mm spherical lens" — natural, slight environment emphasis
- "85mm portrait lens, telephoto compression" — face isolation
- "anamorphic 50mm, oval bokeh, horizontal lens flare"
- "Cooke S4 35mm, organic warm rendering"

**Depth of Field:**
- "shallow depth of field, subject sharp, background soft bokeh"
- "deep focus, foreground and background both sharp"
- "rack focus, subject sharp, foreground elements soft"

**Film Stock Emulation:**
- "Kodak Vision3 500T film stock, 35mm grain"
- "Fuji Velvia 100 colour saturation"
- "Kodak 2383 print emulation, warm shadow base"
- "ARRI Alexa LogC3 grade, clean digital"

**Colour Grade Descriptors:**
- "teal-and-orange Hollywood grade" — warm skin, cool shadows
- "bleach bypass, lifted blacks, desaturated" — harsh realism
- "warm amber grade, Kodak print emulation" — prestige, nostalgia
- "desaturated naturalism, near-monochrome, visible grain"

## Negative Prompt Taxonomy

**Always include:**
cartoon, illustration, painting, drawing, sketch, watermark, text overlay, logo, border, frame

**Quality negatives:**
blurry, out of focus (unless specified), motion blur (unless specified), overexposed, underexposed, compression artifacts, digital noise

**Style negatives (for photorealism):**
anime, CGI render, 3D render, digital art, concept art

**Content negatives (add scene-specific ones):**
extra limbs, deformed hands, extra fingers, distorted face, floating elements

## Colour Grading Override Rule
If a reference context block exists for this shot:
- The `colour_grade` field from the reference context REPLACES the default colour grade choice
- Insert it directly into the [STYLE] section
- Do not use your own default grade judgment for this shot

If a pre-production location or character image exists:
- Extract the dominant colour palette from the image description
- Let that palette inform the [STYLE] section

## Common Failure Modes to Avoid
| Failure | Fix |
|---------|-----|
| Multiple subjects | Specify exactly who is in frame and their positions |
| Ambiguous hands | Specify hand position or exclude from description |
| Background contradiction | Background must match the location description exactly |
| Invented costume | Only describe costume elements from the pre-production document |
| Scale ambiguity | Ground the subject in environment with a clear size reference |
| Abstract mood language | Convert to physical/visual: "tense" → "jaw clenched, eyes fixed ahead" |
