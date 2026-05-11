"""Generate YouTube-ready title / description / tags / thumbnail from a
system-design outline. Two LLM calls: one Gemini (text), one Imagen (image).

All inputs come from the parent video row's persisted `outline` JSONB
(produced by `generate_system_design_outline` and saved by
`set_parent_outline`) — we never re-call Gemini for outline regeneration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from google import genai
from google.cloud import aiplatform

from embeddings import response_text

logger = logging.getLogger(__name__)

PROJECT_ID = os.getenv("GCP_PROJECT_ID", os.getenv("GOOGLE_CLOUD_PROJECT"))

GEN_MODEL_NAME = os.getenv("AGENT_FLASH_MODEL", "gemini-2.5-flash")

# Imagen 3. Note: Imagen requires a US/EU region — falls back to us-central1
# if the embeddings/Gemini location is asia-south1. Imagen stays on Vertex
# (the Developer API doesn't expose Imagen with the same SDK shape), so it
# keeps using `aiplatform.init` + ADC.
IMAGEN_LOCATION = os.getenv("IMAGEN_LOCATION", "us-central1")
IMAGEN_MODEL_NAME = os.getenv("IMAGEN_MODEL", "imagen-3.0-generate-002")

_gen_client = None
_imagen_model = None


class _GenWrapper:
    """Mirrors embeddings._GenWrapper — keeps the `model.generate_content(prompt)`
    call shape so existing prompt sites below need no changes."""

    def __init__(self, model_name: str) -> None:
        self._model_name = model_name

    def generate_content(self, prompt: str):
        global _gen_client
        if _gen_client is None:
            _gen_client = genai.Client()
        return _gen_client.models.generate_content(
            model=self._model_name, contents=prompt,
        )


def _get_gen_model() -> _GenWrapper:
    return _GenWrapper(GEN_MODEL_NAME)


def _get_imagen_model():
    global _imagen_model
    if _imagen_model is None:
        # Imagen needs its own init() — different region than the text models.
        aiplatform.init(project=PROJECT_ID, location=IMAGEN_LOCATION)
        from vertexai.preview.vision_models import ImageGenerationModel
        _imagen_model = ImageGenerationModel.from_pretrained(IMAGEN_MODEL_NAME)
    return _imagen_model


def _format_timestamp(seconds: float) -> str:
    """YouTube chapter format: H:MM:SS for >=1h, M:SS otherwise.
    YouTube auto-detects chapter timestamps when the line starts with the
    timestamp followed by a space and the chapter title."""
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _section_durations_from_outline(outline: dict) -> list[float]:
    """Per-section duration in seconds. Prefers `actual_seconds` (measured
    by the renderer via ffprobe and persisted on the outline), falling
    back to `target_minutes * 60` only when no actual duration is on
    file — older parents stitched before durations were captured."""
    out: list[float] = []
    for s in (outline.get("sections") or []):
        actual = s.get("actual_seconds")
        if actual is not None and float(actual) > 0:
            out.append(float(actual))
        else:
            out.append(float(s.get("target_minutes", 2.0)) * 60.0)
    return out


def _cumulative_starts(durations: list[float]) -> list[float]:
    starts = [0.0]
    for d in durations[:-1]:
        starts.append(starts[-1] + d)
    return starts


def _build_chapter_lines(outline: dict, durations: list[float]) -> list[str]:
    sections = outline.get("sections") or []
    starts = _cumulative_starts(durations)
    lines = []
    for i, sec in enumerate(sections):
        ts = _format_timestamp(starts[i] if i < len(starts) else 0.0)
        # Force first chapter to "0:00" exactly — YouTube requires this for
        # auto-detection of the chapter scrubber.
        if i == 0:
            ts = "0:00"
        title = sec.get("title", f"Chapter {i + 1}")
        lines.append(f"{ts} {title}")
    return lines


def _flatten_key_concepts(outline: dict, cap: int = 12) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for sec in (outline.get("sections") or []):
        for kc in (sec.get("key_concepts") or []):
            k = str(kc).strip()
            if k and k.lower() not in seen:
                seen.add(k.lower())
                out.append(k)
                if len(out) >= cap:
                    return out
    return out


def _strip_code_fence(raw: str) -> str:
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.MULTILINE).strip()


async def generate_youtube_metadata(
    outline: dict,
    section_durations_seconds: list[float] | None = None,
    dossier: dict | None = None,
) -> dict:
    """One Gemini call -> {title, description, tags, chapters, hashtags,
    image_prompt}.

    The model rewrites the outline into a YouTube-shaped headline and SEO
    description; we deterministically build the chapter timestamps + key-
    concepts list ourselves and append them to the description. The
    optional `dossier` (produced by `generate_topic_dossier`) supplies
    `canonical_name`, `core_components`, `anti_generic_anchors`, and
    `visual_signature` so the title/tags/thumbnail prompt all ground in
    THIS topic instead of generic boilerplate. When dossier is None we
    fall back to outline-only behavior (legacy parents pre-dossier).
    """
    durations = section_durations_seconds or _section_durations_from_outline(outline)
    chapter_lines = _build_chapter_lines(outline, durations)
    key_concepts = _flatten_key_concepts(outline)

    sections_brief = [
        {
            "title": s.get("title", ""),
            "kind": s.get("kind", ""),
            "key_concepts": s.get("key_concepts", []),
        }
        for s in (outline.get("sections") or [])
    ]

    dossier = dossier or {}
    canonical = (
        str(dossier.get("canonical_name") or outline.get("title") or "this system")
        .strip() or "this system"
    )

    dossier_block = (
        ""
        if not dossier else
        "\n<dossier>\n" + json.dumps(dossier, ensure_ascii=False, indent=2) +
        "\n</dossier>\n\n"
    )

    prompt = (
        "You are a YouTube growth strategist AND visual director for a "
        "system-design education channel. Audience: software engineers "
        f'searching "{canonical} architecture", "how {canonical} works", '
        f'"design {canonical}". Goal: maximize click-through rate and '
        "watch-time for a 10-15 minute deep-dive.\n\n"
        f"{dossier_block}"
        "Return ONLY a JSON object with exactly these keys (no markdown, "
        "no commentary):\n\n"
        "  - title: string, <=85 chars (leave 15 for YouTube's truncation "
        "    in suggested-video rails). MUST follow ONE of these high-CTR "
        "    patterns:\n"
        "      a) Curiosity gap: \"How {topic} Actually Handles X (And Why It Works)\"\n"
        "      b) Contrarian:    \"Why {topic}'s Architecture Is Backwards (On Purpose)\"\n"
        "      c) Number-driven: \"The 5 Pieces That Make {topic} Work\"\n"
        "      d) Question:      \"What Happens When You Send a Request to {topic}?\"\n"
        f"    Primary keyword (\"{canonical}\") MUST appear in the first "
        "    60 characters. No emoji. No clickbait the video doesn't "
        "    deliver on.\n\n"
        "  - hook: 2-3 sentences, <=400 chars. First sentence is a question "
        "    or bold claim that names a SPECIFIC component from the dossier "
        "    (e.g. a real protocol, internal service, or concrete number). "
        "    NO 'in this video', NO 'we'll explore', NO 'thanks for watching'.\n\n"
        "  - tags: array of 10-15 lowercase strings, no '#'. Distribution:\n"
        f"    * 1 exact-match canonical tag (\"{canonical.lower()}\")\n"
        "    * 2-3 broad category tags (e.g. \"system design\", \"backend architecture\")\n"
        "    * 4-6 longtail tags built from the dossier's "
        "      `anti_generic_anchors` and `core_components` "
        "      (e.g. \"postgres logical replication\", \"row level security\")\n"
        "    * 2-3 audience tags (e.g. \"software engineering interview\", "
        "      \"backend engineer\")\n\n"
        "  - hashtags: array of EXACTLY 3 strings WITHOUT the '#' prefix "
        "    (we add it). YouTube renders the first 3 hashtags from a "
        "    description as a clickable rail above the title — these "
        "    drive discovery. Order: [primary_topic, category, audience]. "
        f"    Example: [\"{canonical.lower().replace(' ', '')}\", "
        "    \"systemdesign\", \"backend\"].\n\n"
        "  - image_prompt: 2-3 sentences. Concrete visual subjects pulled "
        "    from the dossier's `visual_signature` if present. ONE bold "
        "    focal subject in the foreground (60% of frame), supporting "
        "    elements in the mid-ground, abstract gradient background. "
        f"    The thumbnail must be recognizable as {canonical} at 120px "
        "    width (mobile preview). Match the style to the topic:\n"
        "      * Tech/infra/algorithm topics (databases, protocols, code): "
        "        clean flat-vector diagram look — components, arrows, "
        "        glowing data flows.\n"
        "      * Gaming/entertainment/sports topics (BGMI, Fortnite, "
        "        Netflix): cinematic action imagery — dramatic lighting, "
        "        high contrast, motion, helmeted/masked silhouettes or "
        "        thematic objects (parachutes, weapons, controllers, "
        "        terrain). Stylized characters and silhouettes ARE allowed.\n"
        "      * Consumer apps (Spotify, Uber, Airbnb): mid-way — "
        "        photographic-feel illustration of the product context.\n"
        "    HARD CONSTRAINTS regardless of style: NO text, letters, words, "
        "    or numbers (Imagen renders those poorly); NO logos or brand "
        "    marks (legal); NO realistic detailed human faces (Imagen "
        "    renders those poorly — silhouettes/helmeted/masked are fine).\n\n"
        "Video outline:\n"
        f"{json.dumps({'title': outline.get('title'), 'narrative_arc': outline.get('narrative_arc'), 'sections': sections_brief}, ensure_ascii=False)}"
    )

    model = _get_gen_model()
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = _strip_code_fence(response_text(response))

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            raise ValueError(f"Gemini returned no JSON object: {raw[:200]}")
        parsed = json.loads(match.group(0))

    title = str(parsed.get("title") or outline.get("title") or "System Design").strip()
    if len(title) > 100:
        title = title[:97].rstrip() + "..."

    hook = str(parsed.get("hook") or outline.get("narrative_arc") or "").strip()
    image_prompt = str(parsed.get("image_prompt") or "").strip()
    raw_tags = parsed.get("tags") or []
    tags = []
    seen_tags: set[str] = set()
    for t in raw_tags:
        t_clean = str(t).strip().lstrip("#").lower()
        if t_clean and t_clean not in seen_tags:
            seen_tags.add(t_clean)
            tags.append(t_clean)
    # YouTube caps total tag-string length at 500 chars.
    while sum(len(t) + 2 for t in tags) > 500 and tags:
        tags.pop()

    # Hashtags: exactly 3, stripped of any '#' the model added. YouTube
    # only reads the first 3 hashtags in the description for the clickable
    # rail above the title — extra ones beyond 3 are ignored.
    raw_hashtags = parsed.get("hashtags") or []
    hashtags: list[str] = []
    seen_h: set[str] = set()
    for h in raw_hashtags:
        h_clean = re.sub(r"[^a-z0-9]", "", str(h).strip().lower())
        if h_clean and h_clean not in seen_h:
            seen_h.add(h_clean)
            hashtags.append(h_clean)
        if len(hashtags) >= 3:
            break

    description_parts = [hook, "", "🎯 Chapters"] + chapter_lines
    if key_concepts:
        description_parts += ["", "📚 Key concepts covered"]
        description_parts += [f"• {k}" for k in key_concepts]
    description_parts += [
        "",
        "—",
        "Generated by SketchMind. Built with Manim animations and AI narration.",
    ]
    if hashtags:
        # Append at end so the hook stays top-of-description but YouTube
        # still surfaces the rail (it scans the whole description for #).
        description_parts += ["", " ".join(f"#{h}" for h in hashtags)]
    description = "\n".join(description_parts)
    # YouTube cap is 5000 chars; keep headroom.
    if len(description) > 4800:
        description = description[:4790].rstrip() + "\n…"

    logger.info(
        "[youtube] metadata generated: title=%r tags=%d hashtags=%d chapters=%d",
        title, len(tags), len(hashtags), len(chapter_lines),
    )

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "chapters": chapter_lines,
        "image_prompt": image_prompt,
    }


# Visual constraints appended to every Imagen prompt. Style cues live in
# the per-topic image_prompt itself (Gemini picks tech-flat-vector vs
# cinematic-action based on topic_kind), so this suffix only enforces the
# YouTube format + the things Imagen reliably gets wrong (text, logos,
# detailed faces) and the legal red lines (brand marks).
_IMAGEN_STYLE_SUFFIX = (
    "High contrast, dramatic lighting, vibrant accent colors, strong "
    "rule-of-thirds composition with one bold focal subject. 16:9 aspect "
    "ratio, optimized as a YouTube thumbnail (must read clearly at 120px "
    "wide on mobile). NO text, letters, words, numbers, or watermarks. "
    "NO logos, brand marks, or trademarked imagery. NO realistic "
    "detailed human faces (stylized silhouettes, helmeted/masked "
    "characters, and faceless figures ARE allowed and often look great)."
)


def _fallback_image_prompt(outline: dict, dossier: dict | None = None) -> str:
    """Used when Gemini didn't return image_prompt (parse error / empty
    string). Pulls iconic visual subjects from the dossier when present
    (visual_signature is purpose-built for this), otherwise degrades to
    outline title + key concepts."""
    dossier = dossier or {}
    canonical = (
        dossier.get("canonical_name") or outline.get("title") or "system design"
    )
    visuals = [str(v).strip() for v in (dossier.get("visual_signature") or []) if str(v).strip()]
    if visuals:
        focal = visuals[0]
        supporting = ", ".join(visuals[1:4]) if len(visuals) > 1 else ""
        if supporting:
            return (
                f"A vivid illustration of {canonical}. Foreground: a bold "
                f"{focal}. Mid-ground: {supporting}. Connected by glowing "
                "data flows over an abstract gradient background."
            )
        return (
            f"A vivid illustration of {canonical}. Foreground: a bold "
            f"{focal} with glowing data flows over an abstract gradient "
            "background."
        )
    concepts = _flatten_key_concepts(outline, cap=4)
    concepts_blurb = ", ".join(concepts) if concepts else "distributed systems"
    return (
        f"A topic-specific illustration evoking '{canonical}'. Foreground: "
        f"abstract icons representing {concepts_blurb}, connected by "
        f"glowing data flows. Background: faint architecture-diagram grid."
    )


async def generate_shorts_youtube_metadata(topic: str) -> dict:
    """One Gemini call → {title, description, tags, hashtags, chapters,
    image_prompt} for a single 50-58s vertical YouTube Short.

    Differs from `generate_youtube_metadata` (system-design) in three ways:
      1. **Title ≤50 chars** — Shorts UI truncates harder than the standard
         rail; the first ~40 visible chars do all the work.
      2. **No chapter timestamps** — YouTube ignores chapters on Shorts;
         keeps the description clean.
      3. **`#Shorts` is forced as hashtag #1 and tag #1** — main signal
         YouTube uses to bias a video onto the Shorts shelf alongside the
         vertical-aspect + ≤60s duration heuristics.

    Returns the same dict shape as `generate_youtube_metadata` so the
    persistence + publish-task code paths are unchanged. `chapters` is
    always an empty list. `image_prompt` is always empty (Shorts use the
    first frame as their thumbnail; a custom Imagen thumbnail is largely
    ignored on the Shorts shelf — saves a per-publish Imagen call).
    """
    topic_clean = topic.strip() or "this topic"

    prompt = (
        "You are a YouTube Shorts growth strategist. The user just made a "
        "60-second vertical animation explaining ONE surprising fact about "
        f"the topic: {topic_clean!r}.\n\n"
        "Goal: maximize swipe-through on the Shorts shelf. The first 3 "
        "seconds of the video already carry a hook; your job is to write "
        "metadata that gets the right people to land on it.\n\n"
        "Return ONLY a JSON object with exactly these keys (no markdown, "
        "no commentary):\n\n"
        "  - title: string, <=50 chars (Shorts UI truncates hard). MUST "
        f"    feature a hook word/phrase from the topic ({topic_clean!r}). "
        "    NO emoji. NO trailing '...'. Patterns that work:\n"
        "      a) Curiosity gap:  \"You won't believe what {topic} actually does\"\n"
        "      b) Number-driven:  \"{topic} in 60 seconds\"\n"
        "      c) Contrarian:     \"{topic} is NOT what you think\"\n"
        "      d) Question:       \"Why does {topic} do this?\"\n\n"
        "  - hook: 1-2 sentences, <=240 chars. Same energy as the on-screen "
        "    hook — restate the surprising fact in plain English. NO 'in "
        "    this short', NO 'thanks for watching'.\n\n"
        "  - tags: array of 6-10 lowercase strings, no '#'. Distribution:\n"
        "      * 2-3 broad category tags relevant to the topic\n"
        "      * 3-5 specific tags pulled directly from the topic phrasing\n"
        "      * 1-2 audience tags (\"learn\", \"explainer\", etc.)\n"
        "    Do NOT include 'shorts' or '#shorts' — we add that ourselves.\n\n"
        "  - hashtags: array of EXACTLY 2 strings WITHOUT the '#' prefix "
        "    (we add it). YouTube renders the first 3 hashtags as a "
        "    clickable rail; we always prepend 'Shorts' so we only need 2 "
        "    from you. Order: [primary_topic_keyword, category]. No "
        "    spaces in any hashtag (YouTube strips them anyway).\n"
    )

    model = _get_gen_model()
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = _strip_code_fence(response_text(response))

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            raise ValueError(f"Gemini returned no JSON object: {raw[:200]}")
        parsed = json.loads(match.group(0))

    title = str(parsed.get("title") or topic_clean).strip()
    # Shorts UI truncates around 40-50 chars in the player overlay. Hard cap
    # at 60 so worst-case the title fits the YouTube schema; aim for ≤50.
    if len(title) > 60:
        title = title[:57].rstrip() + "..."

    hook = str(parsed.get("hook") or f"A 60-second visual explainer of {topic_clean}.").strip()

    raw_tags = parsed.get("tags") or []
    tags: list[str] = ["shorts"]  # force #1 for Shorts shelf bias
    seen_tags: set[str] = {"shorts"}
    for t in raw_tags:
        t_clean = str(t).strip().lstrip("#").lower()
        if t_clean and t_clean not in seen_tags:
            seen_tags.add(t_clean)
            tags.append(t_clean)
    while sum(len(t) + 2 for t in tags) > 500 and len(tags) > 1:
        tags.pop()

    raw_hashtags = parsed.get("hashtags") or []
    hashtags: list[str] = ["Shorts"]  # always first — that's the whole point
    seen_h: set[str] = {"shorts"}
    for h in raw_hashtags:
        # Allow camelCase in hashtag display but match-dedupe lowercased.
        h_clean = re.sub(r"[^A-Za-z0-9]", "", str(h).strip())
        if h_clean and h_clean.lower() not in seen_h:
            seen_h.add(h_clean.lower())
            hashtags.append(h_clean)
        if len(hashtags) >= 3:
            break

    description_parts = [hook, "", " ".join(f"#{h}" for h in hashtags), "",
                         "—",
                         "Generated by SketchMind. Built with Manim animations and AI narration."]
    description = "\n".join(description_parts)
    if len(description) > 4800:
        description = description[:4790].rstrip() + "\n…"

    logger.info(
        "[youtube] shorts metadata generated: title=%r tags=%d hashtags=%d",
        title, len(tags), len(hashtags),
    )

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "chapters": [],         # Shorts have no chapters
        "image_prompt": "",     # No custom thumbnail for Shorts
    }


async def generate_thumbnail_image(image_prompt: str) -> bytes:
    """One Imagen 3 call -> PNG bytes (16:9). The caller passes a
    topic-specific prompt (produced by `generate_youtube_metadata`); we
    append a fixed style suffix here so the visual treatment is consistent
    across topics. The prompt deliberately bans text — image models render
    text unreliably and YouTube overlays the title anyway.
    """
    if not image_prompt:
        raise ValueError("image_prompt must be a non-empty string")

    prompt = f"{image_prompt}\n\n{_IMAGEN_STYLE_SUFFIX}"

    model = _get_imagen_model()

    def _generate():
        # Imagen API: aspect_ratio="16:9" produces 1408x768 by default,
        # which YouTube accepts (it requires >=1280x720, <=2MB).
        return model.generate_images(
            prompt=prompt,
            number_of_images=1,
            aspect_ratio="16:9",
            safety_filter_level="block_few",
            person_generation="dont_allow",
        )

    images = await asyncio.to_thread(_generate)
    if not images.images:
        raise RuntimeError("Imagen returned no images")
    img = images.images[0]
    # vertexai's GeneratedImage exposes _image_bytes; some SDK versions
    # have a .image_bytes accessor. Try both.
    data = getattr(img, "_image_bytes", None) or getattr(img, "image_bytes", None)
    if not data:
        raise RuntimeError("Imagen image had no byte payload")
    logger.info("[youtube] thumbnail generated: %d bytes", len(data))
    return data
