"""Generate text embeddings + Gemini text completions for semantic caching.

Routes through `google-genai`: with `GOOGLE_GENAI_USE_VERTEXAI=False` and a
`GOOGLE_API_KEY`, calls go to the Gemini Developer API (roomy quotas, no
per-region preview-model gating). With `GOOGLE_GENAI_USE_VERTEXAI=True` and
ADC, the same code targets Vertex — Cloud Run prod stays on Vertex with no
edits.
"""

import asyncio
import json
import logging
import os
import re

from google import genai

logger = logging.getLogger(__name__)

GEN_MODEL_NAME = os.getenv("AGENT_FLASH_MODEL", "gemini-2.5-flash")
# Embedding model name diverges between Vertex and Developer API:
#   Vertex:        text-embedding-004 (768-dim default)
#   Developer API: gemini-embedding-001 (3072-dim default; we pin to 768)
# The pgvector column is `vector(768)`, so we MUST request 768 explicitly on
# the Developer API path.
EMBED_MODEL_NAME = os.getenv(
    "EMBED_MODEL",
    "gemini-embedding-001"
    if os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "False").lower() == "false"
    else "text-embedding-004",
)
EMBED_DIM = 768

_client = None
_gen_wrapper = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        # Client() inspects env: GOOGLE_API_KEY → Developer API,
        # GOOGLE_GENAI_USE_VERTEXAI=True + project/location → Vertex.
        _client = genai.Client()
    return _client


class _GenWrapper:
    """Thin shim so existing call sites keep `model.generate_content(prompt)`.

    Lets us swap the SDK without touching every prompt site below.
    """

    def __init__(self, model_name: str) -> None:
        self._model_name = model_name

    def generate_content(self, prompt: str):
        return _get_client().models.generate_content(
            model=self._model_name, contents=prompt,
        )


def _get_gen_model() -> _GenWrapper:
    global _gen_wrapper
    if _gen_wrapper is None:
        _gen_wrapper = _GenWrapper(GEN_MODEL_NAME)
    return _gen_wrapper


def response_text(response) -> str:
    """Extract text from a `GenerateContentResponse`, multi-part safe.

    `response.text` skips thought parts on google-genai but raises if the
    candidate has multiple non-thought parts (rare, but Gemini 2.5/3 with
    thinking enabled can emit them). We concatenate explicitly to be safe."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    parts = getattr(candidates[0].content, "parts", None) or []
    return "".join(
        p.text for p in parts
        if getattr(p, "text", None) and not getattr(p, "thought", False)
    )


async def normalize_topic(raw_topic: str) -> str:
    """Normalize a user query to a canonical topic phrase using Gemini."""
    model = _get_gen_model()
    prompt = (
        "Extract the core educational topic from this user request. "
        "Return ONLY a concise canonical topic phrase (2-6 words), nothing else.\n"
        "Examples:\n"
        '  "Docker videos" → "Docker"\n'
        '  "what is docker" → "Docker"\n'
        '  "explain photosynthesis to me" → "Photosynthesis"\n'
        '  "how does supply and demand work" → "Supply and Demand"\n'
        '  "Pythagorean theorem" → "Pythagorean Theorem"\n\n'
        f'User request: "{raw_topic}"'
    )
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    normalized = response_text(response).strip().strip('"').strip("'")
    logger.info("Topic normalization: %r → %r", raw_topic, normalized)
    return normalized


async def generate_embedding(text: str) -> list[float]:
    """Generate a 768-dim embedding for the given text."""
    response = await asyncio.to_thread(
        lambda: _get_client().models.embed_content(
            model=EMBED_MODEL_NAME,
            contents=text,
            config={"output_dimensionality": EMBED_DIM},
        )
    )
    return list(response.embeddings[0].values)


async def generate_path_outline(title: str) -> list[str]:
    """Break a high-level title into an ordered list of learning topics.

    Used by the learning-path feature when the user provides only a title and
    wants the AI to design a syllabus. Each returned item is a self-contained
    sub-topic suitable for a single short video lesson.
    """
    model = _get_gen_model()
    prompt = (
        "Design a structured learning path for the topic below. "
        "Break it into 5-8 ordered sub-topics that build on each other from "
        "foundational to advanced. Each sub-topic must be a self-contained "
        "lesson title (3-8 words) suitable for a 1-2 minute educational video. "
        "Phrase each title as a learning outcome the viewer will walk away "
        "with — what they will UNDERSTAND or be able to DO — not as a textbook "
        "chapter heading. Each title must read as something a curious learner, "
        "not a domain expert, would click on. "
        "Return ONLY a JSON array of strings, no markdown, no commentary.\n\n"
        "Example for \"Calculus\":\n"
        '["How limits capture the idea of \\"approaching\\"", '
        '"What a derivative actually measures", '
        '"Shortcuts for differentiating common functions", '
        '"Using derivatives to find max and min", '
        '"How integration sums up infinitely many slices", '
        '"Why derivatives and integrals are inverses", '
        '"Tricks for integrating tougher functions"]\n\n'
        f'Topic: "{title}"'
    )
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = response_text(response).strip()

    # Strip code fences if the model added them despite the instruction.
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()

    try:
        topics = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        topics = json.loads(match.group(0)) if match else []

    cleaned = [str(t).strip() for t in topics if str(t).strip()]
    logger.info("Path outline for %r: %d topics", title, len(cleaned))
    return cleaned[:20]


SYSTEM_DESIGN_SECTION_KINDS = (
    "problem",
    "architecture",
    "possible_solutions",
    "best_solution",
    "tradeoffs",
)


# Keys we expect Gemini to return in a dossier; missing keys are tolerated
# (the outline prompt degrades gracefully if any field is empty).
_DOSSIER_KEYS = (
    "topic_kind",
    "canonical_name",
    "one_liner",
    "core_components",
    "signature_problems",
    "differentiators_vs_alternatives",
    "concrete_numbers",
    "visual_signature",
    "anti_generic_anchors",
)


async def generate_topic_dossier(topic: str) -> dict:
    """Produce a topic-specific fact dossier so downstream prompts (outline,
    YouTube metadata, thumbnail) can ground every chapter in real components
    and real numbers instead of generic distributed-systems boilerplate.

    One Gemini 2.5 Flash call (~1.5s, ~$0.001). The result is persisted on
    the parent video row by the orchestrator, so revise/retry endpoints
    reuse it without re-paying.

    Output schema (all string values UNLESS noted; arrays may be empty if
    the model declines):
      - topic_kind: existing-product | greenfield-design | algorithm | infra-component
      - canonical_name: resolved short name ("Supabase" from "design supabase")
      - one_liner: 1-sentence what-it-is
      - core_components: [str], 4-7 named systems/protocols
      - signature_problems: [str], 2-4 problems that make THIS topic hard
      - differentiators_vs_alternatives: [str], 2-4 contrasts to a named
        competitor
      - concrete_numbers: [str], 2-5 actual numbers (latency, scale)
      - visual_signature: [str], 4-6 iconic visual subjects an illustrator
        would draw — used for the thumbnail prompt
      - anti_generic_anchors: [str], 3-5 phrases that MUST appear in the
        outline. If a transcript doesn't include any of them, the video
        isn't actually about this topic.
    """
    model = _get_gen_model()
    prompt = (
        "You are briefing a video team that will explain the topic below in "
        "a 5-chapter educational video. Produce a fact dossier so every "
        "chapter names real components and concrete numbers — not generic "
        "\"distributed system\" boilerplate.\n\n"
        f'Topic: "{topic}"\n\n'
        "Decide topic_kind first:\n"
        "  - existing-product: a named real system (Supabase, Stripe, "
        "    Cloudflare, Discord, Notion). The dossier should describe the "
        "    system as it is actually built, citing real internal components.\n"
        "  - greenfield-design: a generic capability (\"Design Twitter\", "
        "    \"Design a URL shortener\"). The dossier should describe the "
        "    canonical reference architecture and one or two real-world "
        "    systems that exemplify it.\n"
        "  - algorithm: a single algorithm or data structure (Raft, B-Tree, "
        "    MapReduce).\n"
        "  - infra-component: a single infra primitive (load balancer, "
        "    message queue, CDN).\n\n"
        "Return ONLY a JSON object with these keys (no markdown, no commentary):\n"
        "  - topic_kind: one of the four values above.\n"
        "  - canonical_name: short proper-noun name (e.g. \"Supabase\", "
        "    \"URL Shortener\", \"Raft\"). Strip filler like \"design\".\n"
        "  - one_liner: <=140 chars describing what the topic is.\n"
        "  - core_components: 4-7 strings naming real systems or protocols "
        "    (\"Postgres logical replication\", \"Phoenix WebSocket server\", "
        "    \"GoTrue\"). NEVER generic words like \"database\" or \"queue\" "
        "    on their own.\n"
        "  - signature_problems: 2-4 strings describing what makes THIS "
        "    topic hard (e.g. \"fan-out of Postgres row changes to N "
        "    WebSocket subscribers in <200ms\").\n"
        "  - differentiators_vs_alternatives: 2-4 strings, each starting "
        "    with \"vs <competitor>:\" (e.g. \"vs Firebase: open-source, "
        "    Postgres-native, no vendor lock-in\").\n"
        "  - concrete_numbers: 2-5 strings citing actual numbers. If you "
        "    don't know real numbers, return an empty array — DO NOT "
        "    invent.\n"
        "  - visual_signature: 4-6 strings naming iconic physical or "
        "    graphical objects an illustrator would draw, OPTIMIZED for "
        "    YouTube-thumbnail click-through. Lean dramatic and concrete. "
        "    Examples by category:\n"
        "      * Tech infra (\"Supabase\"): \"Postgres elephant silhouette\", "
        "        \"WebSocket fan-out tree\", \"glowing JWT token chip\".\n"
        "      * Gaming/sports (\"BGMI\", \"Fortnite\"): "
        "        \"helmeted soldier silhouette mid-parachute drop\", "
        "        \"airdrop crate with flare\", \"battle-royale terrain at "
        "        sunset\", \"weapon-loadout silhouette\". Stylized "
        "        characters and dramatic action are encouraged.\n"
        "      * Consumer apps (\"Spotify\"): \"glowing audio waveform\", "
        "        \"floating album-art tiles\", \"earbud silhouette\".\n"
        "    Use vivid, drawable nouns — NOT abstract concepts like "
        "    \"data\" or \"the user experience\".\n"
        "  - anti_generic_anchors: 3-5 strings — the terms a video about "
        "    this topic MUST mention. Lowercase phrasing, no punctuation. "
        "    These are checked against transcripts later.\n\n"
        "Hard rules:\n"
        "  - If you don't know the topic, set topic_kind to "
        "    \"greenfield-design\" and fall back to the canonical reference "
        "    design — never invent components.\n"
        "  - core_components must be REAL. \"PostgreSQL\" is fine; "
        "    \"PostBase\" is not.\n"
        "  - visual_signature must name physical/graphical subjects. "
        "    \"data\" is not visual; \"flowing data packets\" is."
    )
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = response_text(response).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()

    try:
        dossier = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        dossier = json.loads(match.group(0)) if match else {}

    # Coerce every key to a sane type so downstream prompts can substitute
    # the dossier verbatim without runtime KeyError.
    cleaned: dict = {}
    cleaned["topic_kind"] = str(
        dossier.get("topic_kind") or "greenfield-design"
    ).strip().lower()
    if cleaned["topic_kind"] not in {
        "existing-product", "greenfield-design", "algorithm", "infra-component",
    }:
        cleaned["topic_kind"] = "greenfield-design"

    cleaned["canonical_name"] = (
        str(dossier.get("canonical_name") or "").strip() or topic.strip()
    )
    cleaned["one_liner"] = str(dossier.get("one_liner") or "").strip()
    for arr_key in (
        "core_components", "signature_problems",
        "differentiators_vs_alternatives", "concrete_numbers",
        "visual_signature", "anti_generic_anchors",
    ):
        items = dossier.get(arr_key) or []
        cleaned[arr_key] = [
            str(i).strip() for i in items if str(i).strip()
        ][:8]

    logger.info(
        "[dossier] generated for %r: kind=%s name=%r components=%d anchors=%d",
        topic, cleaned["topic_kind"], cleaned["canonical_name"],
        len(cleaned["core_components"]), len(cleaned["anti_generic_anchors"]),
    )
    return cleaned


async def generate_system_design_outline(
    topic: str, dossier: dict | None = None,
) -> dict:
    """Break a system-design topic into a single coherent video, segmented
    into 5 chapters (problem → architecture → possible_solutions →
    best_solution → tradeoffs).

    The output is structured so each chapter knows about the others — every
    section carries the full ordered list of titles plus its own
    transition_in / transition_out so the scriptwriter can write a chapter
    that flows from the previous one and into the next, instead of a
    standalone clip with its own intro/outro.

    Section length is variable: the outline generator estimates
    `target_minutes` per chapter based on substantive depth (1.5–5 min each;
    typical total 10–18 min). The scriptwriter is told to hit that target —
    no padding, no compression.

    Returns:
        {
          "title": str,
          "narrative_arc": str,             # one paragraph: the through-line
          "total_target_minutes": float,
          "sections": [
            {
              "kind": "problem" | ...,
              "title": str,
              "content_brief": str,         # what to teach, with concrete numbers
              "key_concepts": [str],        # 2-5 must-cover ideas
              "diagram_intent": str | None,
              "target_minutes": float,      # 1.5 - 5.0
              "transition_in": str | None,  # how the previous chapter ended
              "transition_out": str | None, # how the next chapter picks up
            },
            ...
          ]
        }
    """
    model = _get_gen_model()
    kinds = ", ".join(SYSTEM_DESIGN_SECTION_KINDS)

    canonical_name = (
        (dossier or {}).get("canonical_name") or topic
    ).strip() or topic
    topic_kind = (dossier or {}).get("topic_kind") or "greenfield-design"

    # Topic-kind-specific framing. The 5-chapter mold stays fixed but the
    # voice changes: for an existing product we describe the choices the
    # team actually made; for a greenfield design we frame the chapters as
    # the design walkthrough the viewer is doing.
    audience_addendum = (
        " Write for a developer who is new to this specific topic. They know "
        "how to code (variables, HTTP, JSON) but they do NOT know this "
        "architecture. Every chapter's `content_brief` must include at least "
        "one named worked example with concrete numbers. Define non-obvious "
        "technical terms (sharding, quorum, eventual consistency, idempotency, "
        "fan-out, hot key, etc.) on first use in plain English. Address the "
        "viewer as `you`."
    )

    if topic_kind == "existing-product":
        framing = (
            f"You are explaining how {canonical_name} actually works "
            "internally. The five chapters describe the real internal "
            "architecture of this product — not a hypothetical redesign. "
            "Each architecture chapter MUST reference real components from "
            "the dossier's `core_components`. Do NOT propose alternative "
            "designs as if you were the original designer; describe the "
            "choices the team actually made and why."
            + audience_addendum
        )
    elif topic_kind == "algorithm":
        framing = (
            f"You are explaining {canonical_name} — a single algorithm or "
            "data structure. \"Architecture\" means the algorithm's "
            "internal mechanics; \"possible_solutions\" means closely "
            "related algorithms it competes with; \"best_solution\" means "
            "when this algorithm is the right choice; \"tradeoffs\" means "
            "where it loses to alternatives."
            + audience_addendum
        )
    elif topic_kind == "infra-component":
        framing = (
            f"You are explaining the infrastructure primitive {canonical_name}. "
            "Each chapter must stay anchored to this primitive — no "
            "generic distributed-systems digressions."
            + audience_addendum
        )
    else:
        framing = (
            f"You are designing {canonical_name} from scratch as a "
            "system-design walkthrough. Ground the design in the canonical "
            "reference architecture from the dossier — name the real "
            "components real systems use to solve this problem."
            + audience_addendum
        )

    dossier_block = (
        ""
        if not dossier else
        "\n<dossier>\n" + json.dumps(dossier, ensure_ascii=False, indent=2) +
        "\n</dossier>\n\n"
    )

    prompt = (
        f"{framing}\n\n"
        f"{dossier_block}"
        "Design ONE coherent long-form video about the topic below. The "
        "video has 5 chapters in this fixed order: " + kinds + ". The "
        "chapters MUST feel like one continuous narrative — chapter 2 "
        "picks up where chapter 1 left off, and so on. Only the first "
        "chapter contains the hook, only the last contains the conclusion.\n\n"
        "Output a JSON object with these top-level fields:\n"
        '- title: 3-8 word title for the whole video.\n'
        '- narrative_arc: one paragraph (3-5 sentences) describing the '
        '  through-line of the entire video — the question we are answering, '
        '  the chosen design, and the key insight the viewer will leave with. '
        '  MUST name at least two `core_components` from the dossier.\n'
        '- total_target_minutes: estimated total length (8-20).\n'
        '- sections: array of 5 chapter objects in fixed order.\n\n'
        "Each chapter must have:\n"
        "- kind: one of (problem | architecture | possible_solutions | best_solution | tradeoffs).\n"
        "- title: 3-8 word chapter title (no chapter numbers — 'The Problem' not 'Chapter 1: The Problem'). "
        f"  At least 3 of the 5 titles should reference {canonical_name} or one of its `core_components`.\n"
        "- content_brief: 4-7 sentences describing the SUBSTANCE to teach. "
        "  Be specific — use real numbers from `concrete_numbers` if available, "
        "  otherwise typical real-world numbers (DAU, QPS, latency budgets, "
        "  storage, throughput). Walk through one concrete example if applicable. "
        "  Each brief must include at least one concrete worked example with "
        "  named entities/numbers, address the viewer as `you`, and define every "
        "  non-obvious technical term on first use in plain English (assume the "
        "  viewer knows code but not this architecture).\n"
        "- key_concepts: 2-5 must-cover ideas in this chapter, each as a short "
        "  noun phrase ('consistent hashing', 'write-through cache', 'CAP tradeoff'). "
        "  Across the 5 chapters, the union of `key_concepts` MUST cover EVERY "
        "  item in the dossier's `anti_generic_anchors`.\n"
        "- target_minutes: float between 1.5 and 5.0. Scale this with how much "
        "  there is to teach in this chapter — do NOT default to a uniform value. "
        "  A simple problem statement might be 1.5 min; a deep architecture walk "
        "  with 6 components might be 4-5 min.\n"
        "- diagram_intent: ONE-paragraph plain-English topology description "
        "  (components and their connections) for kinds architecture, "
        "  possible_solutions, best_solution. MUST list components by their "
        "  real names from `core_components` (e.g. \"Postgres\" not \"the database\", "
        "  \"GoTrue\" not \"the auth service\"). null for problem and tradeoffs.\n"
        "- transition_in: 1 sentence describing how the PREVIOUS chapter ended "
        "  and what the viewer is now expecting. null for the first chapter "
        "  (problem), since nothing precedes it.\n"
        "- transition_out: 1 sentence teasing what the NEXT chapter will cover, "
        "  so the current chapter ends with forward momentum. null for the last "
        "  chapter (tradeoffs), since nothing follows.\n\n"
        "Hard rules:\n"
        "- The video is ONE thing. Do NOT include 'in this video', 'thanks for "
        "  watching', or chapter-level intros/outros in any content_brief.\n"
        "- ANTI-GENERIC CONTRACT: every chapter's `content_brief` MUST name at "
        "  least one item from `core_components` OR `anti_generic_anchors`. "
        "  A chapter that could apply to any real-time system, any database, "
        "  or any API gateway is a failure.\n"
        "- target_minutes should be GENEROUS where the topic requires depth. "
        "  Don't compress.\n"
        "- key_concepts must be substantive — names of techniques, data "
        "  structures, protocols, tradeoffs — not generic words like "
        "  'scalability'.\n\n"
        "SELF-CRITIQUE BEFORE RETURNING: re-read each section. Ask yourself: "
        f'if I replaced "{canonical_name}" with a different system in the '
        "same category, would this section still read identically? If yes, "
        f"rewrite it to name something only {canonical_name} does.\n\n"
        "Return ONLY raw JSON, no markdown, no commentary.\n\n"
        f'Topic: "{topic}"'
    )
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = response_text(response).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()

    try:
        outline = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        outline = json.loads(match.group(0)) if match else {}

    title = str(outline.get("title", topic)).strip() or topic
    narrative_arc = str(outline.get("narrative_arc", "")).strip()
    total_target_minutes = _coerce_float(outline.get("total_target_minutes"), 12.0)
    sections_raw = outline.get("sections") or []

    by_kind = {
        str(s.get("kind", "")).strip(): s
        for s in sections_raw
        if isinstance(s, dict)
    }
    sections: list[dict] = []
    for kind in SYSTEM_DESIGN_SECTION_KINDS:
        s = by_kind.get(kind, {})
        sec_title = str(s.get("title", "")).strip() or _default_section_title(kind, title)
        brief = str(s.get("content_brief", "")).strip() or sec_title
        key_concepts_raw = s.get("key_concepts") or []
        key_concepts = [
            str(k).strip() for k in key_concepts_raw if str(k).strip()
        ][:6]
        intent_raw = s.get("diagram_intent")
        intent = (
            str(intent_raw).strip()
            if intent_raw and kind in ("architecture", "possible_solutions", "best_solution")
            else None
        )
        # Clamp target_minutes into a sensible band. Floor 1.5 keeps the
        # scriptwriter from compressing too far; ceiling 5.0 keeps each
        # render under the 240s Manim subprocess timeout (~30 plays + waits).
        target_minutes = _coerce_float(s.get("target_minutes"), 2.5)
        target_minutes = max(1.5, min(5.0, target_minutes))
        transition_in = (
            None if kind == "problem"
            else str(s.get("transition_in") or "").strip() or None
        )
        transition_out = (
            None if kind == "tradeoffs"
            else str(s.get("transition_out") or "").strip() or None
        )
        sections.append({
            "kind": kind,
            "title": sec_title,
            "content_brief": brief,
            "key_concepts": key_concepts,
            "diagram_intent": intent,
            "target_minutes": target_minutes,
            "transition_in": transition_in,
            "transition_out": transition_out,
        })

    if not narrative_arc:
        # Synthesize a fallback so downstream prompts always have it.
        narrative_arc = (
            f"This video walks through the design of {title}: starting from "
            "the user-facing problem, exploring candidate architectures, "
            "settling on the best fit, and weighing the tradeoffs."
        )

    # Anchor-coverage check: how many of the 5 chapters' (title +
    # content_brief + key_concepts) reference at least one
    # `anti_generic_anchor` term? Surfaces genericness as a tunable signal.
    anchors = [a.lower() for a in (dossier or {}).get("anti_generic_anchors", [])]
    anchored = 0
    if anchors:
        for sec in sections:
            haystack = " ".join([
                sec["title"], sec["content_brief"],
                " ".join(sec["key_concepts"]),
            ]).lower()
            if any(a in haystack for a in anchors):
                anchored += 1
    logger.info(
        "System-design outline for %r: %d sections, %d with diagrams, "
        "target=%.1f min total, grounding=%d/%d chapters reference anchors",
        topic, len(sections), sum(1 for s in sections if s["diagram_intent"]),
        sum(s["target_minutes"] for s in sections),
        anchored, len(sections),
    )
    return {
        "title": title,
        "narrative_arc": narrative_arc,
        "total_target_minutes": total_target_minutes,
        "sections": sections,
    }


def _coerce_float(value, default: float) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _default_section_title(kind: str, topic: str) -> str:
    return {
        "problem": f"The Problem: {topic}",
        "architecture": "Solution Architecture",
        "possible_solutions": "Possible Solutions",
        "best_solution": "Recommended Solution",
        "tradeoffs": "Tradeoffs",
    }.get(kind, kind.replace("_", " ").title())


async def generate_quiz(topic: str, subtopics: list[str]) -> list[dict]:
    """Generate 5 multiple-choice quiz questions about a topic.

    Used to gate path-topic completion: a learner must score >= 80% (4/5)
    before the next path topic unlocks. Cached per video session_id by the
    caller — one Gemini call per unique topic, shared across users.

    Returns a list of dicts: {q, options:[4], correct: int, explain: str}.
    """
    model = _get_gen_model()
    subtopics_block = (
        "\n".join(f"- {s}" for s in subtopics) if subtopics else f"- {topic}"
    )
    prompt = (
        "Generate exactly 5 multiple-choice questions to test comprehension "
        f'of the topic "{topic}", drawing on the following sub-topics covered '
        "in the lesson:\n"
        f"{subtopics_block}\n\n"
        "Each question must have:\n"
        "- A clear, self-contained question (no \"as shown above\" references).\n"
        "- Exactly 4 options.\n"
        "- Exactly one correct option, indicated by its 0-based index.\n"
        "- A brief 1-sentence explanation of why the correct answer is right.\n\n"
        "Return ONLY a JSON array, no markdown, no commentary. Schema:\n"
        '[{"q": "...", "options": ["...", "...", "...", "..."], '
        '"correct": 0, "explain": "..."}, ...]'
    )
    response = await asyncio.to_thread(lambda: model.generate_content(prompt))
    raw = response_text(response).strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()

    try:
        questions = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        questions = json.loads(match.group(0)) if match else []

    cleaned: list[dict] = []
    for q in questions:
        if not isinstance(q, dict):
            continue
        q_text = str(q.get("q", "")).strip()
        opts = q.get("options") or []
        correct = q.get("correct")
        explain = str(q.get("explain", "")).strip()
        if (
            q_text
            and isinstance(opts, list)
            and len(opts) == 4
            and isinstance(correct, int)
            and 0 <= correct < 4
        ):
            cleaned.append({
                "q": q_text,
                "options": [str(o).strip() for o in opts],
                "correct": correct,
                "explain": explain,
            })

    logger.info("Quiz for %r: %d valid questions", topic, len(cleaned))
    return cleaned[:5]
