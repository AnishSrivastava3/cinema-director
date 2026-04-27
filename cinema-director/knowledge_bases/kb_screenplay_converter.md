# Screenplay Converter — Knowledge Base

## WGA Standard Screenplay Format

**Scene Headings (Sluglines)**
- Format: `INT.` or `EXT.` · LOCATION NAME · TIME (`DAY` / `NIGHT` / `DAWN` / `DUSK` / `CONTINUOUS` / `MOMENTS LATER`)
- Example: `EXT. COLLEGE GROUND — DAY`
- Sub-location: `INT. OLSEN VILLA — MASTER BEDROOM — NIGHT`
- Always ALL CAPS. No punctuation at end.

**Action Lines**
- Present tense, active voice, third person
- Describe only what is visible or audible — no internal states
- Example: `Keira's fingers tighten around the bouquet.`
- Introduce characters in ALL CAPS on first appearance: `KEIRA OLSEN (22), sharp-eyed, slight build.`

**Dialogue Blocks**
- Character cue: centered, ALL CAPS
- Parenthetical (optional): centered, lowercase in parentheses — use sparingly
- Dialogue: indented, max ~35 chars wide

**Special Designations**
- Voiceover: `CHARACTER (V.O.)`
- Off-screen: `CHARACTER (O.S.)`
- Narrator/PS sections: `NARRATOR (V.O.)`
- Continued from previous page: `CHARACTER (CONT'D)`

## Input Format Recognition

**Pocket FM / Audio Drama Format**
- Scene headings in brackets: `[Exterior, College Ground, crowded, Day]`
  → Convert to: `EXT. COLLEGE GROUND — DAY`
- PS1/PS2 sections (narrator voiceover lines)
  → Convert to: `NARRATOR (V.O.)` dialogue blocks
- Embedded dialogue in prose (quotation marks)
  → Extract and format as standard dialogue blocks
- Character names in prose before dialogue
  → Convert to character cues above dialogue

**Novel / Prose Format**
- Identify scene boundaries from setting descriptions and time jumps
- Extract dialogue from quotation marks
- Convert prose description to action lines
- Infer INT/EXT from location description

**Stage Play Format**
- Act/scene divisions → scene headings
- Stage directions in parentheses or brackets → action lines
- `CHARACTER:` prefix before dialogue → standard cue format

## Output Rules
- Return ONLY the formatted screenplay text
- Preserve all story content — do not cut, compress, or add content
- Sequential scene numbers
- Characters introduced in ALL CAPS on first appearance only
- No markdown, no explanation, no preamble
