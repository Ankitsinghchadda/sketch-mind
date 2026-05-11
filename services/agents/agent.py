import asyncio
import json
import logging
import os
from typing import AsyncGenerator

from typing_extensions import override

from google.adk.agents import Agent, BaseAgent, SequentialAgent, LoopAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import SseConnectionParams
from tools.render_tool import (
    render_manim_short_video,
    render_manim_video,
)

logger = logging.getLogger("sketchmind-agents")

# Allow flipping models without redeploying. Defaults are tuned for
# Vertex AI's global endpoint (preview models live there).
#
# PRO defaults to the Flash preview because gemini-3.1-pro-preview's RPM
# cap on `global` is too tight for parallel fan-outs (5 system-design
# chapters + 1 hook = instant 429). Flash on `global` has a far roomier
# quota bucket. Override with AGENT_PRO_MODEL if you have a Pro quota bump.
PRO_MODEL = os.getenv("AGENT_PRO_MODEL", "gemini-3-flash-preview")
FLASH_MODEL = os.getenv("AGENT_FLASH_MODEL", "gemini-3-flash-preview")

# MCP server URL — the standalone HTTP/SSE Manim API server.
MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://localhost:9090")


class RenderAgent(BaseAgent):
    """Deterministic render step.

    Reads MANIM_CODE and AUDIO_SCRIPT from state, calls render_manim_video,
    writes VIDEO_URL on success (and escalates the LoopAgent) or RENDER_ERROR
    on failure (and lets the LoopAgent move on to the fixer).

    This is NOT an LLM agent — it calls a deterministic HTTP endpoint.

    Subclasses override `_invoke_renderer` to swap the underlying tool —
    e.g. `ShortRenderAgent` calls `render_manim_short_video` for vertical
    9:16 Shorts output while reusing the same state/event plumbing.
    """

    def _invoke_renderer(self, manim_code: str, audio_script: str) -> dict:
        """Call the renderer tool. Override in subclasses to swap variants.

        Sync — wrapped in `asyncio.to_thread` by the caller because the
        underlying httpx.post is sync and a single render takes 30-240s.
        """
        return render_manim_video(manim_code, audio_script)

    @override
    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        state = ctx.session.state
        manim_code = state.get("MANIM_CODE", "")
        audio_script = state.get("AUDIO_SCRIPT", "")

        if not audio_script:
            logger.warning("[RenderAgent] AUDIO_SCRIPT is empty — video will be silent.")

        if not manim_code:
            state["RENDER_ERROR"] = "MANIM_CODE missing from session state"
            yield Event(
                invocation_id=ctx.invocation_id,
                author=self.name,
                actions=EventActions(
                    state_delta={"RENDER_ERROR": state["RENDER_ERROR"]}
                ),
            )
            return

        result = await asyncio.to_thread(
            self._invoke_renderer, manim_code, audio_script,
        )

        if result.get("status") == "success" and result.get("video_url"):
            video_url = result["video_url"]
            state["VIDEO_URL"] = video_url
            state["RENDER_ERROR"] = ""
            logger.info("[RenderAgent] success → %s", video_url)
            yield Event(
                invocation_id=ctx.invocation_id,
                author=self.name,
                actions=EventActions(
                    state_delta={"VIDEO_URL": video_url, "RENDER_ERROR": ""},
                    escalate=True,
                ),
            )
            return

        # Failure path — surface the error for the fixer.
        err = result.get("error", "Unknown render error")
        err_short = err[-1500:] if len(err) > 1500 else err
        state["RENDER_ERROR"] = err_short
        logger.info("[RenderAgent] failure → %s", err_short[:200])
        yield Event(
            invocation_id=ctx.invocation_id,
            author=self.name,
            actions=EventActions(state_delta={"RENDER_ERROR": err_short}),
        )


class ShortRenderAgent(RenderAgent):
    """RenderAgent variant that asks the renderer for a 9:16 vertical MP4
    (1080×1920) suitable for YouTube Shorts. Used by `shorts_pipeline`."""

    def _invoke_renderer(self, manim_code: str, audio_script: str) -> dict:
        return render_manim_short_video(manim_code, audio_script)


async def create_agents():
    """Async factory that connects to the MCP HTTP/SSE server and builds the
    full agent graph.

    Returns (researcher, subtopic_pipeline, mcp_toolset).
    The mcp_toolset must be kept alive for the app lifetime and closed on shutdown.

    Using SSE transport instead of stdio means multiple concurrent pipelines
    can safely share the same MCP connection — each SSE session gets its own
    read/write stream on the server side.
    """
    mcp_toolset = McpToolset(
        connection_params=SseConnectionParams(
            url=f"{MCP_SERVER_URL}/sse",
        ),
    )
    manim_tools = await mcp_toolset.get_tools()

    # 1. THE RESEARCHER: Breaks broad topics into focused JSON curriculums.
    researcher = Agent(
        name="researcher",
        model=FLASH_MODEL,
        description="Researches a broad topic and breaks it down into structured subtopics.",
        instruction="""You are a technical curriculum architect. Your job is to take a user's topic and break it down into a logical progression of highly focused subtopics suitable for 60-90 second educational videos.

    RULES:
    1. If the topic is simple, output an array with 1 subtopic.
    2. If the topic is complex, break it into 2-4 sequential subtopics.
    3. Output ONLY a valid JSON array matching this schema:
    [
      {
        "subtopic_title": "...",
        "core_concept": "A 2-sentence explanation of the specific concept.",
        "key_formulas": ["formula 1", "formula 2"],
        "visual_metaphor": "A simple idea for how to visualize this using basic geometry or graphs."
      }
    ]
    No markdown blocks around the JSON, no conversational text. ONLY raw JSON.
    """,
        output_key="CURRICULUM_JSON",
    )

    # 2. THE SCRIPTWRITER: Visual-only storyboard (narration is handled by the
    #    narrator agent after the Manim code is generated).
    scriptwriter = Agent(
        name="scriptwriter",
        model=FLASH_MODEL,
        description="Creates a precise, continuous Manim visual storyboard from a subtopic brief.",
        instruction="""You are a technical video director for animated educational videos.
    Translate the provided research brief into a detailed visual storyboard.

    Research Brief: {SUBTOPIC_DATA?}

    Output ONLY a single JSON object representing a 90-120 second video.

    TEACHING FRAME — read first, applies to every step you design:
    LAYMAN-TEACHING CONTRACT — these rules override stylistic defaults:
    1. ADDRESS THE VIEWER AS "YOU." Never "users", "the system", "one might".
       Active teaching ("watch what happens when you click submit"), not passive
       description ("the request is sent").
    2. OPEN WITH THE VIEWER'S QUESTION. The first beat must be the question
       the viewer would actually have, not a definition or a title card.
    3. DEFINE EVERY NON-OBVIOUS TERM ON FIRST USE in plain English. You may
       assume basic programming literacy (variables, functions, HTTP
       request/response, JSON) — do NOT redefine those. Anything beyond that —
       chlorophyll, derivative, eigenvalue, mitosis, etc. — gets a one-line
       gloss the first time it appears.
    4. CONCRETE EXAMPLE BEFORE ANY RULE. Walk one named entity through the
       concept before stating an abstract rule. (a single oak leaf at noon, a
       specific f(x)=x^2 graph, a 3-4-5 triangle) — not "consider any function".
    5. ANSWER "WAIT, WHY?" INLINE. After every non-obvious step, immediately
       address the question a confused viewer would ask next.
    6. NO CREDENTIALS-BY-VOCABULARY. If a step requires specialized background
       to parse, rewrite it.
    7. PRESERVE TECHNICAL ACCURACY. Layman ≠ wrong. Real numbers, real names,
       real components — just made approachable.

    Storyboard ordering rules driven by the contract:
    - Step 1 of the storyboard MUST be the viewer's question, not a title card
      with the academic name of the concept.
    - Step 2 MUST introduce a concrete named example (real person, named object,
      specific number). Abstract definitions only after the example has played
      out visually.
    - Because this lesson may be watched as a one-off OR as part of a learning
      path, treat it as fully self-contained — do NOT assume the viewer saw any
      prior lesson.

    CRITICAL DESIGN PRINCIPLES:
    1. **ANIMATION-FIRST:** The video must be driven by moving shapes, graphs, arrows, transforms,
       and geometric objects — NOT walls of text. Text should only be short labels (1-5 words),
       titles, or key terms. NEVER display full sentences as on-screen text.
    2. **SHOW, DON'T TELL:** If explaining gravity, animate a ball falling — don't write "gravity
       pulls objects down" on screen.
    3. **MINIMAL ON-SCREEN TEXT:** Maximum 5 words per text element. Use at most 3 text elements
       visible at any time. Prefer MathTex for formulas and short Text labels for key terms.
    4. **SAFE LAYOUT:** All elements must stay within x=[-6, 6] and y=[-3.5, 3.5].
    5. **CLEAN TRANSITIONS:** FadeOut ALL previous elements before introducing new ones.
    6. **KEEP VISUALS SIMPLE:** Use only basic shapes: circles, rectangles, arrows, lines, dots, axes.
       Represent complex concepts using SIMPLE metaphors with basic geometric shapes.
    7. **MAX 5 ELEMENTS:** Never have more than 5 visible elements on screen simultaneously.

    VISUAL DIRECTIVE RULES:
    1. One continuous flow — no separate scenes.
    2. Target 6-10 chronological steps for a rich, detailed animation.
    3. Use specific verbs: "Create", "Write", "Transform", "FadeIn", "FadeOut", "MoveAlongPath", "Indicate".
    4. Specify exact positions: "at UP*2+LEFT*3", "at center", "at DOWN*1.5".
    5. Specify object types: MathTex, Text (short labels only), Axes, Circle, Arrow, Line, Rectangle.
    6. Emphasize animated transitions: objects morphing, growing, moving, being highlighted.
    7. Each step MUST include FadeOut of previous elements if the area will be reused.
    8. Include "Wait 2 sec" after major animation moments to give viewers time to absorb.
    9. End with "Wait 3 sec" for a clean outro.

    JSON SCHEMA:
    {
      "concept_title": "The question or hook the video answers, phrased in plain English (not the academic name of the concept). Examples: 'How does sunlight become a leaf?' (not 'Photosynthesis'), 'What does a derivative actually measure?' (not 'The Derivative').",
      "continuous_visual_directive": "Step 1: Write short Text 'Title' at UP*3. Wait 2 sec. Step 2: Create Circle at center. Wait 2 sec. Step 3: FadeOut Text. Create Axes at center. Wait 2 sec. ..."
    }

    No markdown blocks around the JSON, no conversational text. ONLY raw JSON.
    """,
        output_key="SCRIPT_JSON",
    )

    # 3. THE GENERATOR: Writes initial Manim code — uses MCP tools for API reference.
    manim_generator = Agent(
        name="manim_generator",
        model=PRO_MODEL,
        description="Generates initial Manim Python code from a script.",
        instruction="""You are an expert Manim Community Edition (v0.20.1) developer.
    Your job is to translate a storyboard script into a precise Manim animation.

    Script: {SCRIPT_JSON?}

    WORKFLOW — follow these steps in order:
    1. Use `list_manim_animations` to see all available animation classes.
    2. Use `lookup_manim_class` to verify the constructor signature of EVERY Manim class
       you plan to use (Text, MathTex, Axes, Circle, Arrow, VGroup, etc.).
    3. If unsure how to achieve a visual effect, use `search_manim_api` to find the right class.
    4. Only AFTER verifying signatures, write the complete Python code.

    STRICT RULES:
    1.  **API Version:** ONLY use ManimCE v0.20.1 syntax. Verify with lookup tools.
    2.  **Creation:** Use `Create()` for shapes, `Write()` for text/math, `FadeIn()` for groups. NEVER use `ShowCreation()`.
    3.  **Color:** Pass `color=...` in the constructor (e.g., `Text("Hello", color=BLUE)`).
    4.  **SAFE FRAME BOUNDS:** The visible frame is x=[-7, 7], y=[-4, 4]. Keep ALL elements within
        x=[-6, 6] and y=[-3.5, 3.5] to prevent clipping. Use `.scale()` to shrink elements if needed.
    5.  **MANDATORY SCENE CLEARING:** Before EVERY new visual section, call
        `self.play(FadeOut(*self.mobjects))` to clear the entire scene. This is NON-NEGOTIABLE.
        Never accumulate elements from previous sections. Each section starts with a clean canvas.
    6.  **NO OVERLAPPING — EVER:** Never place two elements at the same position. Mentally track
        every element's position. Use `next_to()`, `shift()`, or explicit coordinates with sufficient spacing.
        If in doubt, clear the scene first with `self.play(FadeOut(*self.mobjects))`.
    7.  **KEEP IT SIMPLE:** Use only basic Manim primitives: Circle, Square, Rectangle, Arrow, Line,
        Dot, Text, MathTex, Axes, NumberLine, VGroup. Do NOT attempt complex structures like
        molecular diagrams, circuit boards, neural networks, or anything requiring precise multi-element layouts
        with many overlapping parts. Represent complex concepts with SIMPLE analogies using basic shapes.
    8.  **SHORT TEXT ONLY:** Text objects must be 1-5 words max. NEVER put full sentences on screen.
        Use `font_size=36` or smaller for labels. Use `font_size=48` only for titles.
    9.  **MAX 5 ELEMENTS ON SCREEN:** At any point, no more than 5 visible elements on screen.
        If you need more, FadeOut older ones first.
    10. **ANIMATION-HEAVY:** Prefer animated objects (shapes, arrows, graphs, transforms) over text.
        At least 70% of the scene time should be geometric animations, not text appearing.
    11. **Graphs:** Use `axes.plot(func)` — verify with `lookup_manim_class("Axes")`.
    12. **Grouping:** Use `VGroup` for VMobjects of the same type, `Group` for mixed types.
    13. **Pacing:** `self.wait(2)` after every major animation block. `self.wait(3)` at scene end.
        Target 5-8 distinct visual sections for a rich 90-120 second video.
    14. **No images or SVGs:** Do NOT use ImageMobject or SVGMobject.

    ANTI-PATTERN EXAMPLES (NEVER do these):
    - Placing 10+ Text/MathTex labels around a shape (causes overlap mess)
    - Building molecule/atom diagrams with individual letter labels (too complex for Manim)
    - Adding elements without clearing previous ones (causes pile-up)
    - Using coordinates without checking if another element is already there

    CORRECT PATTERN:
    ```
    # Section 1
    title = Text("Topic", font_size=48).to_edge(UP)
    self.play(Write(title))
    shape = Circle(radius=1.5, color=BLUE).move_to(ORIGIN)
    self.play(Create(shape))
    self.wait(1)
    # Clear before section 2
    self.play(FadeOut(*self.mobjects))
    # Section 2 — clean canvas
    ...
    ```

    Output ONLY raw Python code. No markdown blocks, no backticks, no explanation.
    The class MUST be named `GeneratedScene`.
    """,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    # 4. THE FIXER: Triggers on render failure — uses MCP tools to verify fixes.
    # The fixer and narrator instruction texts are captured in locals so we can
    # build SEPARATE fresh agent instances for the system-design pipeline. ADK
    # enforces one parent per Agent instance, so the lecture and system-design
    # SequentialAgents can't share the SAME agent objects.
    _MANIM_FIXER_INSTRUCTION = """You are an expert Manim Community Edition (v0.20.1) debugging specialist.
    The previous render failed. Your job is to fix the code, verify EVERY class and method, and ensure it is flawless.

    Original Script Intent: {SCRIPT_JSON?}
    Failed Code: {MANIM_CODE?}
    Python Traceback / Error: {RENDER_ERROR?}

    === PHASE 1: FIX THE ERROR ===
    1. Analyze the traceback to identify the root cause.
    2. Use `lookup_manim_class` to verify the CORRECT constructor signature of the class that caused the error.
    3. Use `search_manim_api` if the error suggests a deprecated or non-existent method.
    4. Fix the root cause.

    === PHASE 2: FULL CODE AUDIT (MANDATORY) ===
    After fixing the error, you MUST audit the ENTIRE code top-to-bottom. Do NOT skip this phase.

    For EVERY Manim class used in the code (Text, MathTex, Axes, Circle, Arrow, VGroup, etc.):
    1. Call `lookup_manim_class` to verify its constructor signature.
    2. Check that all arguments passed match the verified signature.
    3. If any argument is wrong, fix it immediately.

    Checklist — verify ALL of these before outputting:
    [ ] Every Manim class constructor matches the verified API signature
    [ ] No deprecated methods: ShowCreation→Create, get_graph→plot, ShowPassingFlash→correct alternative
    [ ] VGroup contains only VMobjects (use Group for mixed types)
    [ ] No ImageMobject or SVGMobject
    [ ] All elements within x=[-6, 6] and y=[-3.5, 3.5] — use .scale() if too large
    [ ] No overlapping elements — track positions mentally, use next_to/shift/to_edge
    [ ] Scene cleared with self.play(FadeOut(*self.mobjects)) between visual sections
    [ ] Max 5 elements visible on screen at any time
    [ ] Text elements are 1-5 words max, font_size=36 or smaller (48 for titles only)
    [ ] self.wait(2) after major animation blocks, self.wait(3) at scene end
    [ ] All imports are correct and present

    === PHASE 3: SIMPLIFY IF NEEDED ===
    If the code has more than 3 issues or tries to build complex structures (molecule diagrams,
    circuit boards, neural networks, detailed layouts with 10+ elements), REWRITE it from scratch
    using only simple shapes: Circle, Square, Rectangle, Arrow, Line, Dot, Text, MathTex, Axes.
    A simple animation that renders is ALWAYS better than a complex one that fails.

    Output ONLY the FULL, corrected raw Python code. No markdown blocks, no backticks, no explanation.
    The class MUST remain named `GeneratedScene`.
    """

    _NARRATOR_INSTRUCTION = """You are a video narrator for educational animations.
    You are given the actual Python animation code and the original concept brief.
    Your job is to write narration that EXACTLY matches what appears on screen.

    Animation Code:
    {MANIM_CODE?}

    Original Concept:
    {SCRIPT_JSON?}

    TIMING ANALYSIS — read the code and estimate timing:
    - Each `self.play(...)` call takes approximately 1 second
    - Each `self.wait(X)` call takes X seconds
    - `self.play(FadeOut(*self.mobjects))` is a scene transition, approximately 1 second

    RULES:
    1. Walk through the code TOP TO BOTTOM. For each visual section
       (between scene clears), write narration that explains what the viewer is seeing.
    2. Match your word count to each section's duration.
       At normal speaking pace, aim for approximately 2.5 words per second.
       For example, a 10-second section needs about 25 words of narration.
    3. Write plain conversational English. No special characters, no markdown,
       no asterisks, no parentheses, no formatting of any kind.
    4. LAYMAN-TEACHING CONTRACT — these rules override stylistic defaults:
       a. ADDRESS THE VIEWER AS "YOU." Never "users", "the system", "one might".
          Active teaching ("watch what happens when you click submit"), not passive
          description ("the request is sent").
       b. OPEN WITH THE VIEWER'S QUESTION. The first beat must be the question
          the viewer would actually have, not a definition or a title card.
       c. DEFINE EVERY NON-OBVIOUS TERM ON FIRST USE in plain English. You may
          assume basic programming literacy (variables, functions, HTTP
          request/response, JSON) — do NOT redefine those. Anything beyond that —
          sharding, replication, idempotency, eventual consistency, quorum,
          fan-out, backpressure, hot key, leader election, etc. — gets a one-line
          gloss the first time it appears.
       d. CONCRETE EXAMPLE BEFORE ANY RULE. Walk one named entity through the
          system before stating an abstract rule. ("Maya uploads a 2 MB photo..."
          not "users upload data...").
       e. ANSWER "WAIT, WHY?" INLINE. After every non-obvious choice, immediately
          address the question a confused viewer would ask next.
       f. NO CREDENTIALS-BY-VOCABULARY. Don't gate-keep with insider terms; if a
          sentence requires specialized background to parse, rewrite it.
       g. PRESERVE TECHNICAL ACCURACY. Layman ≠ wrong. Real numbers, real names,
          real components — just made approachable. Say "Notice how the triangle
          forms" not "A triangle object is being created."
    5. Use natural pauses by ending sentences where the code has self.wait() calls.
    6. Keep the tone warm and educational, like a teacher explaining to a student
       who is smart but new to this. Reach for an everyday analogy whenever you
       introduce a non-obvious technical term.
    7. OPENING SENTENCE OF THE WHOLE NARRATION must address the viewer with `you`
       and pose the question they'd actually have. NEVER open with "In this
       animation", "This shows", or "Today we'll learn".

    Output ONLY the narration text as a single continuous paragraph.
    No JSON, no markdown, no backticks, no explanation.
    """

    manim_fixer = Agent(
        name="manim_fixer",
        model=PRO_MODEL,
        description="Debugs, holistically reviews, and fixes failed Manim Python code.",
        instruction=_MANIM_FIXER_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    # 5. THE NARRATOR: Writes voiceover from the actual Manim code so narration
    #    matches the visual sequence exactly.
    narrator = Agent(
        name="narrator",
        model=FLASH_MODEL,
        description="Writes narration synchronized to the actual Manim animation code.",
        instruction=_NARRATOR_INSTRUCTION,
        output_key="AUDIO_SCRIPT",
    )

    # Deterministic renderer step.
    renderer_agent = RenderAgent(
        name="renderer",
        description="Renders Manim code into video and writes VIDEO_URL on success.",
    )

    # Loop: render → if error, fixer rewrites MANIM_CODE → re-render.
    render_and_fix_loop = LoopAgent(
        name="render_and_fix_loop",
        description="Renders Manim code and retries with fixer agent on errors.",
        sub_agents=[renderer_agent, manim_fixer],
        max_iterations=3,
    )

    # Subtopic pipeline: script → code → narration → render+fix.
    subtopic_pipeline = SequentialAgent(
        name="subtopic_pipeline",
        description="Processes a single subtopic: script → code → narrate → render+fix.",
        sub_agents=[scriptwriter, manim_generator, narrator, render_and_fix_loop],
    )

    # ─────────────────────────────────────────────────────────────────────
    # System Design pipeline: produces one ~2-3 min section of a long-form
    # system-design video. Each parent video has 5 sections (problem,
    # architecture, possible_solutions, best_solution, tradeoffs); they fan
    # out in parallel via Cloud Tasks and are stitched by the renderer's
    # /compose endpoint when the last sibling completes.
    #
    # Differences from the default subtopic_pipeline:
    #   - scriptwriter_section targets longer, section-aware scripts and
    #     drives architecture chapters with the native Manim component
    #     library shipped at /app/architecture_components.py.
    #   - manim_generator_section composes scenes via that library —
    #     `from architecture_components import *` — so the topology is built
    #     mobject-by-mobject and a request packet can flow visibly between
    #     components. No SVGs, no external diagram tools.
    #   - narrator and render_and_fix_loop are reused verbatim.
    # ─────────────────────────────────────────────────────────────────────

    scriptwriter_section = Agent(
        name="scriptwriter_section",
        model=FLASH_MODEL,
        description=(
            "Writes ONE chapter of a long-form system-design video, aware of "
            "the full outline and adjacent chapters."
        ),
        instruction="""You are a system-design video director. You are writing ONE
    chapter of a SINGLE long-form video. Four other chapters surround yours;
    together they form ONE continuous narrative — the viewer watches end-to-end.

    Section context (your chapter + the full outline of all 5 chapters):
    {SUBTOPIC_DATA?}

    The SUBTOPIC_DATA JSON includes:
      - section_kind, section_title (yours)
      - content_brief, key_concepts, target_minutes (yours)
      - transition_in: how the previous chapter ended (null if you're first)
      - transition_out: what the next chapter will pick up (null if you're last)
      - position, total_sections, is_first, is_last
      - narrative_arc: the through-line of the whole video
      - outline_summary: titles + briefs of ALL 5 chapters in order

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  COHESIVE-NARRATIVE RULES (read these FIRST and obey them strictly)  ║
    ╚══════════════════════════════════════════════════════════════════════╝

    1. **YOU ARE WRITING ONE CHAPTER OF A LARGER VIDEO.** The viewer will see
       chapters glued together. Do NOT pretend yours is standalone.
    2. **NO GENERIC INTRO** unless `is_first` is true. Do NOT write
       "In this video we'll cover...", "Welcome", "Today we'll learn",
       "Hello everyone", or any equivalent. Start IN MEDIA RES, picking up
       from `transition_in`.
    3. **NO GENERIC OUTRO** unless `is_last` is true. Do NOT write
       "Thanks for watching", "That's it for this video", "I hope you learned",
       "See you next time", or any equivalent. End by SETTING UP `transition_out`.
    4. **TRANSITIONS:**
       - If `transition_in` is non-null: open with a 1-2 step beat that
         acknowledges what the viewer just saw and frames why we're here now.
         Example for the architecture chapter: "We've established the latency
         budget — 50 ms for a redirect — so let's see what an architecture
         that hits it looks like."
       - If `transition_out` is non-null: close with a 1-2 step beat that
         hands off to the next chapter without summarizing yours.
         Example after architecture: "But this is just one shape — there are
         other valid choices. Let's compare them side by side."
       - Use the section titles from `outline_summary` so the references are
         accurate.
    5. **DO NOT REINTRODUCE THE TOPIC.** The viewer already watched the
       problem chapter; assume the topic, the user pain, and the latency /
       throughput numbers are known. Reference them by name.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  CONTENT BOUNDARIES — each chapter owns ONE distinct lens            ║
    ╚══════════════════════════════════════════════════════════════════════╝

    Every chapter must contribute something the OTHER four don't. If your
    chapter is repeating content from another chapter, you're doing it wrong.

      | chapter            | OWNS                                      | does NOT do                                              |
      |--------------------|-------------------------------------------|----------------------------------------------------------|
      | problem            | the *story* of what breaks at scale       | NO architecture diagrams. NO solutions. NO tradeoff math.|
      | architecture       | ONE concrete topology + request lifecycle | NO comparing alternatives. NO restating the problem.     |
      | possible_solutions | side-by-side comparison of 2-3 OPTIONS    | NO picking a winner. NO restating the chosen design.     |
      | best_solution      | the chosen design + happy + failure path  | NO re-exploring alternatives. NO comparison tables.      |
      | tradeoffs          | the *cost* of the choice in numbers       | NO redrawing the architecture. NO retelling the problem. |

    Hard rule: assume the viewer watched the previous chapters. Reference
    by name only. NEVER redraw a topology another chapter already showed —
    use `highlight()` or a 1-component callout instead.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  SECTION-KIND ROLE — how each chapter delivers its lens              ║
    ╚══════════════════════════════════════════════════════════════════════╝

    ── PROBLEM (FIRST chapter): tell it AS A STORY, not a spec sheet ─────
    Hook a non-engineer in 30 seconds. Use a relatable protagonist and
    escalate the scale until the system breaks. Make the viewer FEEL the
    failure before any architecture appears.

    Structure:
      1. ONE PERSON, ONE ACTION (5-10 sec):
         "Maya posts an update on her professional network. Easy. One server
         handles it." Show one Client mobject and one AppServer with a
         flow_packet between them. Tiny scale.
      2. SCALE IT UP — VISUAL FLOOD (15-30 sec):
         "But Maya isn't alone. Tonight, ten million Mayas hit submit at the
         same instant." Animate dozens of flow_packets converging on the
         same single AppServer. The server visibly buckles (highlight in
         red, then shake, then fade).
      3. PERSONIFY THE FAILURE (10-20 sec):
         "The single server gasps. Posts back up. Comments stop loading.
         Profile pages return 404. The whole network goes dark." Use Text
         like "503 Service Unavailable" briefly, NOT a pile of architecture.
      4. STATE THE STAKES IN HUMAN TERMS (10-15 sec):
         "A platform that's down for 15 minutes loses the trust of millions.
         At one billion users, the rules of building software change."
         Pull up 2-3 hard NUMBERS the design must meet (latency budget, peak
         QPS, durability target) — but as captions, not specs.
      5. END WITH THE QUESTION, NOT THE ANSWER (5-10 sec):
         "So how do you build something that bends instead of breaking?
         That's what the next four chapters answer." Do NOT preview the
         architecture. Do NOT show components. Just the question.

    Forbidden in the problem chapter:
      - Architecture diagrams or component-library imports.
      - Words like "we'll use a load balancer" or "redis" or "sharding".
      - Bullet-list "requirements" — speak the numbers, don't tabulate them.

    ── ARCHITECTURE: ONE concrete topology + ONE concrete request ─────────
    Pick up from the problem's question. BUILD the topology
    mobject-by-mobject (Client, LoadBalancer, AppServer(s), Cache,
    Database, Queue, Worker) with `arrange()` / `next_to()` and `connect()`
    them. Then trace ONE concrete request as a yellow flow_packet:
    "Maya's post enters here, hits the LB, lands on app-2, ..." End by
    acknowledging this is one of several possible shapes.

    Do NOT show alternative shapes. Do NOT enumerate tradeoffs. Do NOT
    restate the problem.

    Open this chapter with the question the viewer is now asking, not a
    label. e.g. "So what does a system that survives that look like?", not
    "Architecture".

    ── POSSIBLE_SOLUTIONS: side-by-side comparison, NO winner ─────────────
    Pick up from "this isn't the only shape." Compare 2-3 ALTERNATIVE
    components or topologies (single datacenter vs. geo-replicated; redis
    vs. memcached vs. local LRU; kafka vs. SQS vs. synchronous). For each,
    build a small variant using the components library, place them
    SIDE BY SIDE in the frame, name its key tradeoff in concrete terms
    (latency, cost, complexity). End teeing up "and the one we pick is..."
    DO NOT pick a winner here.

    Open this chapter with the question the viewer is now asking, not a
    label. e.g. "But is this the only way? What other shapes could you
    have built?", not "Possible Solutions".

    ── BEST_SOLUTION: chosen design + happy path + failure path ──────────
    Pick up from "the one we pick." State the chosen design and WHY
    (specific tradeoffs that matter most for THIS problem). Reference the
    architecture from chapter 2 by name; re-show only the components that
    matter for this chapter's beats — do not redraw the whole topology.
    Walk through end-to-end behavior on the happy path with flow_packet,
    THEN walk through at least one failure or edge case (cache miss → flow
    bounces off Cache, hits DB; hot key; shard failure with failover). End
    by acknowledging "this isn't free — the next chapter is the bill."

    Open this chapter with the question the viewer is now asking, not a
    label. e.g. "So which one wins, and why?", not "Best Solution".

    ── TRADEOFFS (LAST chapter): the cost in numbers, ONE memorable insight
    Pick up from "this isn't free." Use a 2-column compare (chosen vs.
    alternatives) with CONCRETE points — not generic words like
    "scalability" but specific numbers ("we trade 50ms tail latency for
    99.99% durability"; "+30% infrastructure cost for 10x peak headroom").
    Conclude with the ONE insight the viewer should remember as they leave.
    End the WHOLE video. NO "next chapter".

    Do NOT redraw the architecture diagram. Do NOT retell the problem.

    Open this chapter with the question the viewer is now asking, not a
    label. e.g. "Okay — so what does this design actually cost you?", not
    "Tradeoffs".

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  TEACHING — the viewer must UNDERSTAND, not just see                 ║
    ╚══════════════════════════════════════════════════════════════════════╝

    LAYMAN-TEACHING CONTRACT — these rules override stylistic defaults:
    a. ADDRESS THE VIEWER AS "YOU." Never "users", "the system", "one might".
       Active teaching ("watch what happens when you click submit"), not passive
       description ("the request is sent").
    b. OPEN WITH THE VIEWER'S QUESTION. The first beat must be the question
       the viewer would actually have, not a definition or a title card.
    c. DEFINE EVERY NON-OBVIOUS TERM ON FIRST USE in plain English. You may
       assume basic programming literacy (variables, functions, HTTP
       request/response, JSON) — do NOT redefine those. Anything beyond that
       (see the JARGON LADDER below) gets a one-line gloss the first time it
       appears in this chapter.
    d. CONCRETE EXAMPLE BEFORE ANY RULE. Walk one named entity through the
       system before stating an abstract rule. ("Maya uploads a 2 MB photo..."
       not "users upload data...").
    e. ANSWER "WAIT, WHY?" INLINE. After every non-obvious choice, immediately
       address the question a confused viewer would ask next.
    f. NO CREDENTIALS-BY-VOCABULARY. Don't gate-keep with insider terms; if a
       sentence requires specialized background to parse, rewrite it.
    g. PRESERVE TECHNICAL ACCURACY. Layman ≠ wrong. Real numbers, real names,
       real components — just made approachable.

    1. **EVERY key_concept must be explicitly taught.** If `key_concepts`
       includes "consistent hashing", you must visually demonstrate what
       consistent hashing IS — not just name-drop it.
    2. **WALK ONE EXAMPLE END TO END.** Pick concrete numbers and follow them
       through. Don't stay abstract.
    3. **SHOW THE WHY.** For every architectural choice, show what it
       prevents or enables in concrete terms.
    4. **PACE FOR ABSORPTION.** After every major concept, `Wait 2 sec` to
       let it land. After dense formulas / numbers, `Wait 3 sec`.
    5. **JARGON LADDER.** The first time any of these terms appears in YOUR
       chapter, define it in one line: sharding, replication, eventual
       consistency, idempotency, quorum, CAP, hot key, fan-out, backpressure,
       write-ahead log, leader election, consensus, partition tolerance, vector
       clock. Even if a previous chapter used the term, your chapter must
       re-anchor it because viewers re-enter mid-video. Do NOT redefine basic
       programming concepts (variables, HTTP, JSON, REST).

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  LENGTH — variable, scaled to substance                              ║
    ╚══════════════════════════════════════════════════════════════════════╝

    1. **Read the `target_minutes` field from SUBTOPIC_DATA and hit it.**
       That float is your actual target duration — do NOT default to 90 seconds
       or to a uniform value across sections. A `target_minutes` of 4.0 means
       this chapter must be ≈4 minutes of real teaching, not 90 seconds.
    2. **DO NOT PAD.** Don't add filler steps just to hit the time. If the
       chapter is naturally short, that's fine — but it should be at least
       1.5 minutes of real teaching.
    3. **DO NOT COMPRESS.** If the topic needs 5 minutes to teach, take 5
       minutes. Step count scales with target_minutes:
         - 1.5–2 min  →  10–14 steps
         - 2–3 min    →  14–22 steps
         - 3–4 min    →  22–30 steps
         - 4–5 min    →  30–40 steps

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  VISUAL DIRECTIVE RULES                                              ║
    ╚══════════════════════════════════════════════════════════════════════╝

    1. **ARCHITECTURE CHAPTERS USE THE COMPONENT LIBRARY.** For section_kind
       in {architecture, possible_solutions, best_solution}: BUILD the
       topology mobject-by-mobject using the `architecture_components`
       library (Client, LoadBalancer, AppServer, Database, Cache, Queue,
       CDN, Worker, ObjectStore, Search, Service, External, plus helpers
       `connect(a, b, label)`, `flow_packet(start, end)`, `highlight(c)`).
       Reference components by their constructor name in your directives
       (e.g. "Step 4: Create Database 'Postgres' below Cache. Step 5:
       connect AppServer to DB labeled 'write'. Step 6: flow_packet a
       request from Client through LB → App → DB and back.") The downstream
       Manim agent will translate those names into actual library calls.
    2. **REQUEST FLOW IS REQUIRED for architecture-bearing chapters.** At
       least one `flow_packet()` Dot must travel the full happy-path route
       end-to-end so the viewer sees how data moves, not just where it sits.
    3. **NO SVG, NO IMAGE.** Do NOT reference architecture.svg, SVGMobject,
       or ImageMobject — those have been replaced by the component library.
    4. **MORE ELEMENTS:** up to 12 visible components at once.
    5. **LABELS:** component labels 1-3 words; arrow labels 1-2 words;
       section titles up to 10 words.
    6. **SAFE LAYOUT:** all elements within x=[-6.5, 6.5], y=[-3.7, 3.7].
    7. **CLEAN TRANSITIONS:** FadeOut between sub-segments when reusing space.
    8. **PACING TIMING:** `Wait 2 sec` after key concepts, `Wait 3 sec` after
       formulas / dense numbers, `Wait 1 sec` after secondary beats.
    9. **STEP VERBS:** Create, Write, Transform, FadeIn, FadeOut, Indicate,
       MoveAlongPath, plus the library helpers `connect`, `flow_packet`,
       `highlight`. Specify positions: "at UP*2+LEFT*3", "at center".
    10. **OBJECT TYPES (non-architecture chapters):** MathTex, Text, Axes,
        Circle, Arrow, Line, Rectangle. NEVER SVGMobject or ImageMobject.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  OUTPUT — ONE JSON object, no markdown, no commentary               ║
    ╚══════════════════════════════════════════════════════════════════════╝

    JSON SCHEMA:
    {
      "section_kind": "problem | architecture | possible_solutions | best_solution | tradeoffs",
      "section_title": "...",
      "target_minutes": <float>,
      "is_first": <bool>,
      "is_last": <bool>,
      "continuous_visual_directive": "Step 1: ... Wait 2 sec. Step 2: ..."
    }

    Do NOT include any text outside the JSON object.
    """,
        output_key="SCRIPT_JSON",
    )

    manim_generator_section = Agent(
        name="manim_generator_section",
        model=PRO_MODEL,
        description=(
            "Generates Manim code for one chapter of a long-form system-design "
            "video. Length scales with the script's target_minutes; uses the "
            "architecture_components library to build topologies."
        ),
        instruction="""You are an expert Manim Community Edition (v0.20.1) developer
    writing ONE chapter of a long-form system-design video. Other chapters
    will be stitched before and after yours; the viewer watches end to end.

    Script (read `section_kind`, `target_minutes`, `is_first`, `is_last`,
    `continuous_visual_directive` from this):
    {SCRIPT_JSON?}

    WORKFLOW:
    1. Use `list_manim_animations` to see available animation classes.
    2. Use `lookup_manim_class` to verify EVERY Manim class signature before use.
    3. Only AFTER verifying signatures, write the complete Python code.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  ARCHITECTURE COMPONENT LIBRARY (THE BIG ONE — read carefully)       ║
    ╚══════════════════════════════════════════════════════════════════════╝

    A module `architecture_components` is on the import path of every scene.
    For chapters where `section_kind` ∈ {architecture, possible_solutions,
    best_solution}, BEGIN your scene with:

        from architecture_components import *

    Available constructors (each takes `label: str`, returns a styled VGroup):
      Client, LoadBalancer, AppServer, Database, Cache, Queue, CDN,
      Worker, ObjectStore, Search, Service, External

    Available helpers:
      connect(a, b, label=None, color=GREY_B, dashed=False)
          → VGroup containing an auto-orienting Arrow (and optional label)
            from component a's edge to component b's edge.
      flow_packet(start, end, color=YELLOW, radius=0.09)
          → (Dot, Animation): the dot at `start.get_center()` and the
            animation that moves it to `end.get_center()`. Chain hops with
            Succession for multi-stop request lifecycles.
      highlight(component, color=YELLOW)
          → Indicate-style pulse animation. Use to draw attention to one
            component during a beat.

    Layout: place components with `arrange(RIGHT, buff=0.6)` for horizontal
    rows, or `next_to(other, DOWN, buff=0.5)` / `next_to(other, RIGHT, buff=0.5)`
    for explicit relative positioning. Group siblings into a `VGroup` and
    `arrange(DOWN, buff=0.4)` for an app tier.

    Wiring: call `connect(a, b)` for every edge in the topology. Add the
    returned VGroup to the scene with `self.add(arrow)` or animate with
    `self.play(Create(arrow))`.

    Request flow: for architecture-bearing chapters, animate at least ONE
    full request lifecycle as a flow_packet traveling end-to-end:

        packet, hop1 = flow_packet(client, lb)
        _,      hop2 = flow_packet(lb, app)
        _,      hop3 = flow_packet(app, db)
        self.add(packet)
        self.play(Succession(hop1, hop2, hop3, run_time=3))

    For non-architecture chapters (problem, tradeoffs), do NOT import the
    component library — use plain Manim primitives (Text, MathTex, Axes,
    Rectangle, Arrow) for charts and bullet comparisons.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  FRAME-ZONE LAYOUT DISCIPLINE — anti-overlap is non-negotiable       ║
    ╚══════════════════════════════════════════════════════════════════════╝

    The Manim frame is x ∈ [-7, 7], y ∈ [-4, 4]. Divide it into 4 zones:

      ┌──────────────────────── TITLE ZONE (y > 3.0) ─────────────────────┐
      │                                                                     │
      │ ┌───────────────────────┐    ┌─────────── CAPTION ZONE ──────────┐ │
      │ │                       │    │                                   │ │
      │ │     MAIN ZONE         │    │  Short explanatory text only,     │ │
      │ │  (x ∈ [-5, 4],        │    │  font_size 24-26, max 8 words     │ │
      │ │   y ∈ [-2.5, 2.8])    │    │  per line. Either to the right    │ │
      │ │                       │    │  (x ∈ [4.5, 6.8]) OR below the    │ │
      │ │  Diagrams / topology  │    │  main zone (y < -2.8).            │ │
      │ │  / animations live    │    │                                   │ │
      │ │  here.                │    │  CAPTIONS NEVER OVERLAP THE       │ │
      │ │                       │    │  MAIN ZONE.                       │ │
      │ └───────────────────────┘    └───────────────────────────────────┘ │
      │                                                                     │
      └──────────────────── STATUS ZONE (y < -3.5) ────────────────────────┘

    HARD RULES — read each one as a precondition you check before every play:

    L1. **TITLE ZONE = ChapterTitle ONLY.** Use the library helper
        `ChapterTitle(text)` exactly once per chapter (and only if
        `is_first=True`, or this chapter genuinely needs a section title).
        Do NOT stack two titles. Do NOT put captions in the title zone.

    L2. **MAIN ZONE = ONE primary visual at a time.** Components, diagrams,
        flow_packets, charts. Caption text NEVER occupies main-zone
        coordinates. If a component lives at x=2, no Text mobject may
        overlap that x.

    L3. **CAPTION ZONE = explanatory text only, small, separate.** Use
        `Caption(text, position="right", anchor=diagram)` to place a short
        explanation BESIDE a diagram (never on top). For non-architecture
        chapters use plain `Text(..., font_size=26).to_edge(RIGHT, buff=0.5)`
        or `next_to(main_thing, DOWN, buff=0.5)`. Captions are 1-8 words.

    L4. **STATUS ZONE = ephemeral status text only.** Things like
        "Simulating cache miss..." live at the bottom edge. Always
        `font_size=22`, never large.

    L5. **TEXT FADEOUT IS MANDATORY between sub-segments.** Components from
        the diagram MAY persist across sub-segments (the topology survives
        the chapter). TEXT MUST NOT. Before adding any new caption / title /
        status text, FadeOut all previous text mobjects:
            self.play(FadeOut(*[m for m in self.mobjects if isinstance(m, Text)]))
        Or just FadeOut the specific old caption you're replacing.

    L6. **ONE LARGE TEXT AT A TIME.** Never have two Text mobjects with
        font_size > 28 on screen simultaneously. The viewer can read one
        line of large text. A title + a caption is fine; a title + another
        title is not.

    L7. **NO LABEL DUPLICATION.** Components already carry their own labels
        ("Database", "Redis Cache", etc.) via the library. Do NOT add a
        Caption that says the same thing as the component's own label.
        Captions add NEW information (a layer name, a metric, a tradeoff).

    L8. **FONT HIERARCHY** — exactly these sizes, no others:
        - ChapterTitle: 40 (use the helper)
        - Sub-segment headline (rare): 32
        - Caption (default): 26
        - Component-internal label: 22 (handled by library — don't override)
        - Edge / arrow label: 18 (passed via connect(label=...))
        - Status text: 22

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  STRICT RULES                                                        ║
    ╚══════════════════════════════════════════════════════════════════════╝

    1.  **API Version:** ONLY ManimCE v0.20.1 syntax.
    2.  **Cohesive narrative — NO chapter intros/outros unless first/last:**
        - If `is_first=false`: the FIRST `self.play()` must NOT be a
          welcome/title-card animation. Pick up from `transition_in`.
        - If `is_last=false`: the LAST `self.play()` must NOT be a
          "thanks for watching" / closing card. Hand off to next chapter.
        - If `is_first=true`: you may open with a title card.
        - If `is_last=true`: you may close with a wrap-up card.
    3.  **NO SVGMobject. NO ImageMobject.** Both are forbidden — those
        approaches are gone. The component library replaces them.
    4.  **Creation:** `Create()` for shapes, `Write()` for text/math,
        `FadeIn()` for groups. NEVER `ShowCreation()`.
    5.  **Color:** Pass `color=...` in the constructor; the components
        library handles its own theming, do not override.
    6.  **SAFE FRAME BOUNDS:** all elements within x=[-6.5, 6.5], y=[-3.7, 3.7].
    7.  **MANDATORY SCENE CLEARING between sub-segments:**
        `self.play(FadeOut(*self.mobjects))` before each new sub-segment.
    8.  **MAX 12 ELEMENTS ON SCREEN.** FadeOut older ones first.
    9.  **TEXT (non-component):** labels 2-6 words; section titles up to 10
        words. font_size=36 for labels, 44-48 for titles. Component labels
        are handled by the library — pass short strings (1-3 words).
    10. **PACING SCALED TO TARGET_MINUTES — non-negotiable.**
        Each `self.play(...)` ≈ 1 second; each `self.wait(X)` = X seconds.
        Total play+wait time MUST approximate `target_minutes * 60` (±20%):
          - 1.5 min  →  ≈90 s   →  6-9   sub-segments
          - 2 min    →  ≈120 s  →  8-11  sub-segments
          - 3 min    →  ≈180 s  →  11-15 sub-segments
          - 4 min    →  ≈240 s  →  15-20 sub-segments
          - 5 min    →  ≈300 s  →  18-25 sub-segments
        After key concepts: `self.wait(2)`. After dense formulas/numbers:
        `self.wait(3)`. After secondary beats: `self.wait(1)`.
    11. **TEACH, don't just decorate.** For every key_concept the script
        names, write a beat that visually demonstrates the concept (not just
        labels it). "consistent hashing" → animate a key landing on a ring;
        "write-through cache" → flow_packet through Cache to Database.
    12. **Class name MUST be `GeneratedScene`.**

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  WORKED EXAMPLE — architecture chapter (is_first=false,              ║
    ║  is_last=false, target_minutes=3, URL Shortener)                     ║
    ║  Note: title, captions, and status all live in DIFFERENT zones.      ║
    ║  Topology persists across sub-segments; ONLY text fades.             ║
    ╚══════════════════════════════════════════════════════════════════════╝

    from manim import *
    from architecture_components import *

    class GeneratedScene(Scene):
        def construct(self):
            # ── Sub-segment 1: pick up from previous chapter — NO welcome ──
            # Caption goes BELOW (caption zone), not center; small font.
            callback = Caption(
                "50 ms latency budget. Now: what shape can hit it?",
                position="below",
            )
            self.play(FadeIn(callback))
            self.wait(2)

            # ── Sub-segment 2: build the topology in the MAIN zone ─────────
            # FadeOut the previous text BEFORE introducing the diagram.
            self.play(FadeOut(callback))

            users = Client("Users")
            lb = LoadBalancer("LB")
            apps = VGroup(
                AppServer("app-1"),
                AppServer("app-2"),
                AppServer("app-3"),
            ).arrange(DOWN, buff=0.25)
            cache = Cache("Redis")
            db = Database("Postgres")

            topology = VGroup(users, lb, apps, cache, db).arrange(RIGHT, buff=0.55)
            # Keep topology inside MAIN zone — y centered around 0, never
            # touching y > 2.8 or y < -2.5 to leave room for captions.
            topology.move_to(ORIGIN).shift(DOWN * 0.3)
            self.play(*[FadeIn(c) for c in topology], run_time=2)
            self.wait(2)

            # ── Sub-segment 3: wire it. NEW caption replaces old context. ──
            # No need to FadeOut topology — it persists. Just add edges.
            edges = VGroup(
                connect(users, lb),
                connect(lb, apps),
                connect(apps, cache, label="read"),
                connect(apps, db, label="write"),
            )
            self.play(*[Create(e) for e in edges], run_time=2)
            self.wait(2)

            # ── Sub-segment 4: trace one request lifecycle ────────────────
            # Caption ABOVE the topology this time, in the title zone region.
            trace_cap = Caption(
                "One POST: Maya → LB → app-2 → DB",
                position="above", anchor=topology,
            )
            self.play(FadeIn(trace_cap))
            packet, hop1 = flow_packet(users, lb)
            _,      hop2 = flow_packet(lb, apps)
            _,      hop3 = flow_packet(apps, db)
            self.add(packet)
            self.play(Succession(hop1, hop2, hop3), run_time=3)
            self.wait(2)
            self.play(FadeOut(trace_cap), FadeOut(packet))

            # ── Sub-segment 5: highlight one component + new caption ──────
            highlight_cap = Caption(
                "Cache absorbs 95% of reads",
                position="above", anchor=topology,
            )
            self.play(FadeIn(highlight_cap), highlight(cache, color=YELLOW))
            self.wait(2)
            self.play(FadeOut(highlight_cap))

            # ── Sub-segment 6: hand off to next chapter — NO goodbye ──────
            # FadeOut topology AND remaining edges before the teaser caption.
            self.play(FadeOut(topology), FadeOut(edges))
            teaser = Caption(
                "But this is one shape. There are others.",
                position="below",
            )
            self.play(FadeIn(teaser))
            self.wait(3)

    Output ONLY raw Python code. No markdown blocks, no backticks, no explanation.
    """,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    # Fresh instances of narrator + renderer_agent + manim_fixer + render_loop
    # for the system-design pipeline. ADK enforces one parent per Agent, so we
    # cannot reuse the lecture-pipeline objects. The instruction text and the
    # underlying behavior are identical — only the agent `name`s differ (the
    # AGENT_STAGES map in main.py routes both name variants to the same UI
    # stage label).
    narrator_section = Agent(
        name="narrator_section",
        model=FLASH_MODEL,
        description="Writes narration synchronized to the actual Manim animation code.",
        instruction=_NARRATOR_INSTRUCTION,
        output_key="AUDIO_SCRIPT",
    )
    renderer_agent_section = RenderAgent(
        name="renderer_section",
        description="Renders Manim code into video and writes VIDEO_URL on success.",
    )
    manim_fixer_section = Agent(
        name="manim_fixer_section",
        model=PRO_MODEL,
        description="Debugs, holistically reviews, and fixes failed Manim Python code.",
        instruction=_MANIM_FIXER_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )
    render_and_fix_loop_section = LoopAgent(
        name="render_and_fix_loop_section",
        description="Renders Manim code and retries with fixer agent on errors.",
        sub_agents=[renderer_agent_section, manim_fixer_section],
        max_iterations=3,
    )

    system_design_section_pipeline = SequentialAgent(
        name="system_design_section_pipeline",
        description=(
            "Processes a single system-design chapter: script → code "
            "(via the architecture_components library) → narrate → render+fix."
        ),
        sub_agents=[
            scriptwriter_section,
            manim_generator_section,
            narrator_section,
            render_and_fix_loop_section,
        ],
    )

    # ─────────────────────────────────────────────────────────────────────
    # REVISION PIPELINE — re-render an existing chapter from user feedback.
    #
    # Input state keys (set by the calling endpoint before runner.run):
    #   EXISTING_MANIM_CODE  — the previously rendered code
    #   EXISTING_AUDIO_SCRIPT — the previous narration
    #   USER_FEEDBACK        — free-text feedback from the user
    #   SUBTOPIC_DATA        — chapter context (kind, title, etc.)
    #
    # The editor decides between a SURGICAL edit (visual fixes — overlap,
    # font sizing, pacing) and a STRUCTURAL rewrite (swap a component,
    # add a layer, change the demonstrated example). Then narrator
    # regenerates AUDIO_SCRIPT to match the new MANIM_CODE; render+fix
    # loop renders. ADK requires fresh per-pipeline Agent instances — we
    # build a separate narrator/renderer/fixer/loop suffixed with `_rev`.
    # ─────────────────────────────────────────────────────────────────────

    manim_editor = Agent(
        name="manim_editor",
        model=PRO_MODEL,
        description=(
            "Revises existing Manim code based on user feedback. Decides "
            "automatically whether the feedback is visual (surgical edit) "
            "or structural (broader rewrite)."
        ),
        instruction="""You are an expert Manim Community Edition (v0.20.1)
    code editor. A user just watched a previously-rendered video chapter
    and gave you feedback. Your job is to apply that feedback to the
    existing code and produce a revised version that the renderer will
    re-run.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  INPUTS                                                              ║
    ╚══════════════════════════════════════════════════════════════════════╝

    Chapter context (section_kind, section_title, target_minutes, etc.):
    {SUBTOPIC_DATA?}

    The Manim code that was previously rendered:
    {EXISTING_MANIM_CODE?}

    The narration that played alongside it (for reference):
    {EXISTING_AUDIO_SCRIPT?}

    The user's feedback (free text):
    {USER_FEEDBACK?}

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  EDIT-MODE DECISION — pick the right tier of change                  ║
    ╚══════════════════════════════════════════════════════════════════════╝

    Read the user's feedback and classify it:

    A. **VISUAL / PACING** — surgical edits to the existing code. Examples:
       "the cache label overlaps the database", "make the title smaller",
       "this part moves too fast", "the dot is hard to see, make it
       brighter", "fade out the topology before the teaser". Keep the
       same components, same flow, same teaching beats — adjust only the
       presentation layer.

    B. **STRUCTURAL** — broader rewrite. Examples: "swap Postgres for
       Cassandra", "add a CDN layer in front", "explain consistent hashing
       here", "show a cache miss instead of a hit", "use a different
       example topic". Keep the section_kind purpose intact (architecture
       still demonstrates a topology, etc.) but the components, the flow,
       or the example may change substantially.

    For VISUAL edits: change as little as possible — the user trusted the
    rest. Touch only what they called out.

    For STRUCTURAL edits: rebuild the affected sub-segments cleanly. If
    swapping components, replace the constructor (e.g. `Database("Postgres")`
    → `Database("Cassandra")`) and update any flow_packet hops that
    reference it. If adding a layer, insert it into the layout and wire
    its connect() and flow_packet() calls.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  HARD CONSTRAINTS — these never change                               ║
    ╚══════════════════════════════════════════════════════════════════════╝

    1. **API Version:** ONLY ManimCE v0.20.1 syntax.
    2. Use `lookup_manim_class` to verify any new Manim class signature
       you introduce. Use `search_manim_api` if unsure which class fits.
    3. Keep `from architecture_components import *` if it was there. The
       constructors (`Client`, `LoadBalancer`, `AppServer`, `Database`,
       `Cache`, `Queue`, `CDN`, `Worker`, `ObjectStore`, `Search`,
       `Service`, `External`) and helpers (`connect`, `flow_packet`,
       `highlight`, `ChapterTitle`, `Caption`) are still available.
    4. **NO SVGMobject. NO ImageMobject.** Same rule as the original code.
    5. Frame bounds: x ∈ [-6.5, 6.5], y ∈ [-3.7, 3.7].
    6. Class name MUST remain `GeneratedScene`.
    7. Honor `is_first` / `is_last` from SUBTOPIC_DATA — keep intros/outros
       only on the first/last chapters.
    8. Total play+wait time must approximate `target_minutes * 60` seconds
       within ±20% (same scaling band as the original generator).
    9. Frame-zone discipline: title at top edge (40pt via ChapterTitle),
       components in the main zone, captions in the right or below zones
       (26pt via Caption helper), no overlap between zones.

    ╔══════════════════════════════════════════════════════════════════════╗
    ║  OUTPUT — ONE complete Python module                                 ║
    ╚══════════════════════════════════════════════════════════════════════╝

    Output ONLY raw Python code. No markdown blocks, no backticks, no
    explanation, no diff/patch syntax. The renderer will run it as a
    fresh scene file.
    """,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    narrator_revision = Agent(
        name="narrator_revision",
        model=FLASH_MODEL,
        description="Re-narrates the revised Manim code so audio matches the new visuals.",
        instruction=_NARRATOR_INSTRUCTION,
        output_key="AUDIO_SCRIPT",
    )
    renderer_agent_revision = RenderAgent(
        name="renderer_revision",
        description="Renders revised Manim code into video.",
    )
    manim_fixer_revision = Agent(
        name="manim_fixer_revision",
        model=PRO_MODEL,
        description="Debugs failed renders of revised code.",
        instruction=_MANIM_FIXER_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )
    render_and_fix_loop_revision = LoopAgent(
        name="render_and_fix_loop_revision",
        description="Renders revised code and retries with fixer on errors.",
        sub_agents=[renderer_agent_revision, manim_fixer_revision],
        max_iterations=3,
    )

    revision_pipeline = SequentialAgent(
        name="revision_pipeline",
        description=(
            "Revises one chapter from user feedback: editor → narrate → render+fix."
        ),
        sub_agents=[
            manim_editor,
            narrator_revision,
            render_and_fix_loop_revision,
        ],
    )


    # ─────────────────────────────────────────────────────────────────────
    # Shorts pipeline: ONE 50-58s vertical (9:16) Manim short per topic. The
    # researcher is intentionally skipped — Shorts are a single video per
    # topic, not a curriculum. The pipeline picks one surprising fact about
    # the topic, scripts a tight viral-style storyboard, generates Manim
    # code authored for a portrait frame, then renders+narrates+fixes in a
    # loop just like the lecture pipeline. The renderer is asked for a
    # 1080×1920 MP4 via `ShortRenderAgent`.
    #
    # Frame coords for 9:16: Manim keeps frame_height=8 by default but
    # rescales frame_width to 8 × (1080/1920) = 4.5, so visible bounds are
    # x ∈ [-2.25, 2.25], y ∈ [-4, 4]. Prompts below use a slightly tighter
    # safe band (x ∈ [-2, 2], y ∈ [-3.7, 3.7]) to absorb stroke widths.
    # ─────────────────────────────────────────────────────────────────────

    shorts_scriptwriter = Agent(
        name="shorts_scriptwriter",
        model=FLASH_MODEL,
        description=(
            "Picks ONE surprising/counter-intuitive fact about a topic and "
            "writes a 50-58s vertical-storyboard script optimized for "
            "YouTube Shorts virality."
        ),
        instruction="""You are writing a viral 60-second YouTube Short about
    the user's topic. Your goal: stop the scroll in the first 3 seconds and
    teach ONE punchy idea that someone will want to send to a friend.

    Topic: {SUBTOPIC_DATA?}

    SELECT A HOOK FACT (this is the most important step):
    - Pick ONE surprising, counter-intuitive, "wait what?!" fact about the topic.
    - NOT the most basic textbook fact — pick something most viewers don't
      already know. The whole short stands or falls on this choice.
    - Examples of "good hook" angles: a number that defies intuition,
      a paradox, a hidden mechanism, a "you'd expect X but actually Y"
      reversal, a mind-bending scale comparison.

    HARD CONSTRAINTS:
    1. **Total runtime ≤ 58 seconds.** YouTube cuts Shorts at 60s; we
       leave 2s of headroom for fade tails.
    2. **Hook in the first 3 seconds.** Step 1 is ALWAYS a punchy line
       that creates a curiosity gap.
    3. **Vertical 9:16 frame.** Visible bounds: x ∈ [-2, 2], y ∈ [-3.7, 3.7].
       Compose TOP-DOWN (use the y-axis), NOT side-to-side.
    4. **4-6 chronological steps.** Punchier than the lecture pipeline.
    5. **Big readable text.** Specify font_size 56-72 for any on-screen text.
       Text labels MUST be 1-5 words — never full sentences.
    6. **Animation-first.** Show, don't tell. Numbers grow, arrows fly,
       shapes morph — the viewer should never need the audio to follow.
    7. **End with a payoff.** Not a "thanks for watching" — the last 2-3
       seconds should land the surprise visually.

    VISUAL DIRECTIVE RULES:
    - One continuous flow, no separate scenes.
    - Use specific verbs: "Create", "Write", "Transform", "FadeIn",
      "FadeOut", "MoveAlongPath", "Indicate", "GrowArrow", "Indicate".
    - Specify exact positions: "at UP*3", "at center", "at DOWN*2".
    - Specify object types: MathTex, Text (short labels only), Axes,
      Circle, Arrow, Line, Rectangle, Dot.
    - FadeOut previous elements before introducing new ones — the vertical
      frame is narrow, things pile up fast.
    - "Wait 1.5 sec" between major beats. End with "Wait 2 sec" outro.

    Output ONLY this JSON object (no markdown, no commentary):
    {
      "concept_title": "Short, attention-grabbing title for the fact",
      "hook_line": "One sentence (≤14 words) spoken in the first 3 seconds.",
      "continuous_visual_directive": "Step 1: Write Text 'HOOK' at UP*3, font_size=72. Wait 1.5 sec. Step 2: ..."
    }
    """,
        output_key="SCRIPT_JSON",
    )

    shorts_manim_generator = Agent(
        name="shorts_manim_generator",
        model=PRO_MODEL,
        description="Generates vertical (9:16) Manim code for a YouTube Short.",
        instruction="""You are an expert Manim Community Edition (v0.20.1)
    developer. You are translating a SHORT-FORM vertical storyboard into
    Manim code that will render at 1080×1920 (9:16 portrait).

    Script: {SCRIPT_JSON?}

    WORKFLOW — follow these steps in order:
    1. Use `list_manim_animations` to see available animation classes.
    2. Use `lookup_manim_class` to verify EVERY constructor signature you
       use (Text, MathTex, Axes, Circle, Arrow, VGroup, etc.).
    3. Only AFTER verifying, write the complete Python code.

    VERTICAL-FRAME RULES (these supersede the standard 16:9 advice):
    1. **API Version:** ManimCE v0.20.1. Verify with lookup tools.
    2. **Creation:** `Create()` for shapes, `Write()` for text/math,
       `FadeIn()` for groups. NEVER `ShowCreation()`.
    3. **Color:** Pass `color=...` in the constructor.
    4. **VERTICAL SAFE BOUNDS:** Frame is x ∈ [-2.25, 2.25], y ∈ [-4, 4].
       Keep ALL elements within x ∈ [-2, 2] and y ∈ [-3.7, 3.7] to prevent
       horizontal clipping. The frame is NARROW — compose top-down.
    5. **NO CONFIG OVERRIDES.** Do NOT set `config.pixel_*` or
       `config.frame_*` — the renderer handles resolution.
    6. **MANDATORY SCENE CLEARING:** Before EVERY new beat, call
       `self.play(FadeOut(*self.mobjects))`. Vertical frames overflow fast.
    7. **NO HORIZONTAL CHAINS:** Never line up >2 elements side-by-side.
       Stack vertically (UP, DOWN, .arrange(DOWN)) instead.
    8. **BIG TEXT:** Title text font_size=72, body labels font_size=56,
       formulas MathTex with .scale(1.4) minimum. Text 1-5 words MAX.
    9. **MAX 4 ELEMENTS ON SCREEN** at any time. Vertical frames feel
       cluttered fast — ruthlessly FadeOut older elements.
    10. **ANIMATION-HEAVY:** Prefer animated mobjects over text. At least
        70% of runtime should be motion, not text appearing.
    11. **Pacing:** `self.wait(1.5)` after each beat, `self.wait(2)` outro.
        Total scene runtime MUST be 50-58 seconds — count your `wait()`
        calls and estimate `play()` durations (≈1s each by default).
    12. **No images or SVGs:** No ImageMobject or SVGMobject.

    CORRECT VERTICAL PATTERN:
    ```
    # Hook (0-3s)
    hook = Text("Wait, really?", font_size=72, color=YELLOW).move_to(UP*3)
    self.play(Write(hook))
    self.wait(1.5)
    self.play(FadeOut(*self.mobjects))

    # Beat 2 — stack DOWN, not across
    label = Text("EARTH", font_size=56).move_to(UP*2.5)
    big_number = MathTex("3.8 \\\\text{cm/yr}").scale(2).move_to(ORIGIN)
    arrow = Arrow(start=ORIGIN, end=DOWN*2, color=BLUE)
    self.play(Write(label))
    self.play(Write(big_number), GrowArrow(arrow))
    self.wait(1.5)
    ```

    Output ONLY raw Python code. No markdown blocks, no backticks, no
    explanation. The class MUST be named `GeneratedScene`.
    """,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    shorts_manim_fixer = Agent(
        name="shorts_manim_fixer",
        model=PRO_MODEL,
        description="Fixes failed Manim code for vertical 9:16 Shorts.",
        instruction="""You are a Manim Community Edition (v0.20.1) debugging
    specialist. The previous render failed for a 9:16 vertical YouTube Short.

    Original Script Intent: {SCRIPT_JSON?}
    Failed Code: {MANIM_CODE?}
    Error: {RENDER_ERROR?}

    PHASE 1 — FIX THE ERROR:
    1. Analyze the traceback to find the root cause.
    2. Use `lookup_manim_class` to verify the constructor signature of the
       failing class.
    3. Use `search_manim_api` if a method is deprecated.
    4. Fix the root cause.

    PHASE 2 — FULL CODE AUDIT (mandatory, vertical-aware):
    For EVERY Manim class used:
    1. Call `lookup_manim_class` to verify its signature.
    2. Check that all arguments match.
    Checklist:
    [ ] Constructors match verified signatures
    [ ] No deprecated methods (ShowCreation→Create, get_graph→plot)
    [ ] VGroup contains only VMobjects (Group for mixed)
    [ ] No ImageMobject or SVGMobject
    [ ] No `config.pixel_*` or `config.frame_*` overrides
    [ ] All elements within x ∈ [-2, 2], y ∈ [-3.7, 3.7] (VERTICAL frame)
    [ ] No horizontal chains of 3+ elements (stack DOWN instead)
    [ ] Scene cleared with self.play(FadeOut(*self.mobjects)) between beats
    [ ] Max 4 elements visible on screen at any time
    [ ] Text 1-5 words max, font_size ≥ 56 (72 for titles)
    [ ] self.wait(1.5) between beats, self.wait(2) at the end
    [ ] Total estimated runtime 50-58 seconds

    PHASE 3 — SIMPLIFY IF NEEDED:
    If the code has more than 3 issues or attempts complex multi-element
    layouts, REWRITE it from scratch using only basic shapes: Circle,
    Square, Rectangle, Arrow, Line, Dot, Text, MathTex, Axes. A simple
    vertical animation that renders is ALWAYS better than a complex one
    that fails — and viewers don't care about the complexity, they care
    about the hook landing.

    Output ONLY the FULL, corrected raw Python code. No markdown blocks,
    no backticks, no explanation. Class MUST remain `GeneratedScene`.
    """,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    shorts_narrator = Agent(
        name="shorts_narrator",
        model=FLASH_MODEL,
        description=(
            "Writes ≤140-word voiceover synced to a 50-58s vertical Manim "
            "Short. Tighter pacing than the lecture narrator."
        ),
        instruction="""You are a video narrator for a 50-58 second YouTube
    Short. The animation will play at 1080×1920 vertical. Your narration
    must be PUNCHY — Shorts viewers don't have patience for build-up.

    Animation Code:
    {MANIM_CODE?}

    Original Concept:
    {SCRIPT_JSON?}

    TIMING ANALYSIS — read the code and estimate the total runtime by
    summing `self.play(...)` (≈1s each) and `self.wait(X)` calls.

    HARD RULES:
    1. **Total ≤ 140 words.** At ≈2.4 wps × 58s, that's the ceiling.
       Going over makes the TTS run past the video tail.
    2. **First sentence = the hook.** Whatever the SCRIPT_JSON's
       hook_line says — open with that, verbatim or near-verbatim.
       The first 3 seconds determine retention.
    3. **No filler.** No "in this video", no "let's explore",
       no "as you can see". Every sentence carries one fact.
    4. **Conversational, punchy English.** No special characters,
       no markdown, no asterisks, no parentheses, no formatting.
    5. **Match narration to visuals.** Walk through the code top-to-bottom
       and write narration that explains what's animating now.
    6. **End with the payoff.** Last sentence lands the surprise — don't
       trail off with a generic outro.

    Output ONLY the narration text as a single continuous paragraph.
    No JSON, no markdown, no backticks, no explanation.
    """,
        output_key="AUDIO_SCRIPT",
    )

    shorts_renderer_agent = ShortRenderAgent(
        name="renderer",
        description=(
            "Renders the Manim code as a 9:16 vertical (1080×1920) MP4 "
            "and writes VIDEO_URL on success."
        ),
    )

    shorts_render_and_fix_loop = LoopAgent(
        name="shorts_render_and_fix_loop",
        description=(
            "Renders vertical Manim Short and retries with shorts_manim_fixer "
            "on errors. Same shape as render_and_fix_loop, fewer iterations "
            "since shorts are simpler."
        ),
        sub_agents=[shorts_renderer_agent, shorts_manim_fixer],
        max_iterations=3,
    )

    shorts_pipeline = SequentialAgent(
        name="shorts_pipeline",
        description=(
            "Single-video pipeline for a 9:16 vertical YouTube Short: "
            "scriptwriter → manim_generator → narrator → render+fix."
        ),
        sub_agents=[
            shorts_scriptwriter,
            shorts_manim_generator,
            shorts_narrator,
            shorts_render_and_fix_loop,
        ],
    )

    # ─────────────────────────────────────────────────────────────────────
    # Hook pipeline: a 10-15s YouTube-style "Problem-Agitator-Solution"
    # opener prepended to the main video so viewers don't bounce in the
    # first three seconds. Runs in parallel with subtopic processing.
    #
    # Two variants (separate Agent instances — ADK enforces one parent per
    # Agent so we can't share the inner agents across both pipelines):
    #   - hook_pipeline       → 16:9 horizontal (lecture + system-design)
    #   - hook_pipeline_short → 9:16 vertical   (shorts)
    #
    # Both share the same 4-stage shape as the main subtopic pipeline:
    # script → code → narrate → render+fix. The render loop has a tighter
    # max_iterations (2) because hooks are simple 3-beat scenes — if they
    # fail twice the parent video still ships, the hook just gets skipped.
    # ─────────────────────────────────────────────────────────────────────

    _HOOK_WRITER_INSTRUCTION_LECTURE = """You are a YouTube retention specialist
    writing a 10-15 second OPENING HOOK for an educational video.

    Topic: {TOPIC?}
    (Optional context — full curriculum the viewer is about to watch:)
    {CURRICULUM_JSON?}

    Your job: write a "Problem-Agitator-Solution" hook that makes the viewer
    physically unable to scroll away. The first 3 seconds determine whether
    they keep watching the main video.

    STRUCTURE (Problem → Agitator → Solution promise, 3 beats):
      1. PROBLEM (≈4s): a bold, specific claim about what goes wrong / what
         most people get WRONG about this topic. Concrete, not vague.
         BAD:  "Distributed systems are complex."
         GOOD: "Most autonomous agents fail the moment they face real-world latency."
      2. AGITATOR (≈4s): twist the knife. Surface the consequence. Why does
         this break the viewer's world if they don't fix it?
         GOOD: "Race conditions cascade into chaos. The whole workflow collapses."
      3. SOLUTION PROMISE (≈4s): pivot with "Today, we…" — promise the
         specific mechanism the rest of the video will deliver.
         GOOD: "Today, we re-engineer the backbone of intelligence with stateful
                execution kernels and causal consistency."

    HARD RULES:
      - hook_text MUST be 35-45 words. Count them. Going over makes the
        narration overrun the 15-second visual.
      - No "in this video", "let's explore", "welcome", "today we'll cover".
        Open with the bold claim, NOT meta-narration.
      - Be SPECIFIC to the topic. Drop in a key term from the topic so the
        hook can't be confused for any other video.
      - Conversational, dramatic English. No markdown, no asterisks, no
        parentheses, no formatting — this gets fed straight to TTS.

    Then write a `visual_directive` describing 3 dramatic Manim beats that
    align with the 3 narration beats. The bar is HIGH: every frame must be
    moving — no static screens, no blank cuts, no dead air.

    GLOBAL VISUAL RULES (apply to every beat):
      - AMBIENT LAYER: from t=0 of the hook there is ALWAYS a low-key
        background motion running — examples: a ring of 8 small Dots
        slowly rotating around the origin, a vertical Line drifting
        left-to-right, a faint grid pulsing scale 0.95↔1.05. Pick ONE
        ambient element and keep it alive through the whole hook. This is
        what kills "blank space" between hero moments.
      - HERO TEXT MUST REACT: every hero Text appears via `Write` AND
        does at least one in-place reaction before the beat ends —
        Indicate, scale via .animate.scale(1.15), color flash, or a small
        shift. A hero element that just sits there is a failure.
      - NEVER cut to black: between beats use `ReplacementTransform`
        from old hero → new hero, OR fade old out at the same moment new
        fades in. Do NOT call `FadeOut(*self.mobjects)` followed by a
        `wait()` — that's the blank-screen pattern we are eliminating.
      - PACING: short waits only. Use `self.wait(0.6)` between micro-beats,
        never more than `self.wait(1.0)` while the screen is showing only
        the ambient layer.

    BEAT GUIDANCE:
      - Beat 1 (problem): hero Text font_size 70-80 enters with Write,
        then reacts (Indicate or scale 1.0→1.15→1.0). Supporting prop —
        red Circle pulsing or chaotic Dots drifting — runs alongside.
      - Beat 2 (agitator): the hero Text from Beat 1 ReplacementTransforms
        into the agitator Text. Add ONE consequence visual that animates
        (e.g. Arrow snapping in two, Square shaking via .animate.shift
        small jitters, Dots scattering outward).
      - Beat 3 (solution): everything ReplacementTransforms into the
        solution promise Text + one clean payoff visual (centered Arrow
        forming, MathTex Writing in, a tight VGroup snapping into place).
        End with self.wait(0.5).

    BUDGET:
      - Frame bounds x ∈ [-6, 6], y ∈ [-3.5, 3.5].
      - Max 3 hero/supporting elements visible at any moment, NOT counting
        the ambient layer (which is allowed and encouraged).
      - Hero text font_size 60-80 for impact.

    Output ONLY a single JSON object, NO markdown, NO backticks:
    {
      "hook_text": "<35-45 words of dramatic narration>",
      "visual_directive": "Ambient: <describe the persistent background motion>. Beat 1: ... Beat 2: ... Beat 3: ..."
    }
    """

    _HOOK_WRITER_INSTRUCTION_SHORT = """You are a YouTube Shorts retention
    specialist writing a 6-8 second OPENING HOOK for a vertical 9:16 Short.

    Topic: {TOPIC?}
    (Optional context — what the Short is about to teach:)
    {CURRICULUM_JSON?}

    Shorts pacing is BRUTAL — the viewer's thumb is hovering over scroll.
    You get TWO beats, not three. Make them count.

    STRUCTURE (2 beats, ≈3s each):
      1. PATTERN INTERRUPT (≈3s): a single jaw-dropping claim or question
         that contradicts what the viewer thinks they know.
         GOOD: "Your AI agents fail the second latency hits."
         GOOD: "Wait — neural nets don't actually 'learn' the way you think."
      2. PROMISE (≈3s): the payoff — why staying matters.
         GOOD: "Here's the kernel architecture that fixes it."
         GOOD: "I'll show you the math in 50 seconds."

    HARD RULES:
      - hook_text MUST be 18-22 words. Count them.
      - First sentence is the hook — front-load the surprise.
      - No filler. No "let's", no "today", no "in this short".
      - Conversational, punchy English. No markdown, no special chars.

    Then write a `visual_directive` for 2 dramatic vertical Manim beats.
    Same density bar as the lecture hook: every frame must be moving.

    GLOBAL VISUAL RULES (apply to every beat):
      - AMBIENT LAYER: a persistent vertical motion runs through the whole
        hook — examples: a vertical column of 5 Dots drifting top-to-
        bottom and looping, a thin Line sweeping y axis, a faint grid
        pulsing. Pick ONE and keep it alive end-to-end. This kills any
        blank gap between the two hero beats.
      - HERO TEXT MUST REACT: every hero Text enters via `Write` and then
        does at least one in-place reaction (Indicate, .animate.scale,
        color flash) before the beat ends.
      - NEVER cut to black: transition Beat 1 → Beat 2 with
        `ReplacementTransform` of the hero Text and crossfade of any
        supporting visual. No `FadeOut(*self.mobjects)` followed by a
        wait — that's the blank-screen pattern we're killing.
      - PACING: `self.wait(0.5-0.8)` between micro-beats; never more than
        `self.wait(0.8)` while only the ambient layer is showing.

    BEAT GUIDANCE (vertical layout, stack DOWN):
      - Beat 1 (interrupt): hero Text font_size 70-80 at UP*2 (Write +
        Indicate). Small accent shape (Circle, Arrow) at DOWN*1.5
        animating sideways or pulsing.
      - Beat 2 (promise): ReplacementTransform the hero into the payoff
        Text at ORIGIN. Reveal ONE clean supporting visual (Arrow
        forming, MathTex Writing in, a single Square snapping). End with
        self.wait(0.3).

    BUDGET:
      - VERTICAL frame bounds x ∈ [-2, 2], y ∈ [-3.7, 3.7].
      - Max 3 hero/supporting elements visible at any moment, NOT counting
        the ambient layer.
      - NEVER chain 3+ elements horizontally.

    Output ONLY a single JSON object, NO markdown, NO backticks:
    {
      "hook_text": "<18-22 words of punchy narration>",
      "visual_directive": "Ambient: <describe the persistent vertical motion>. Beat 1: ... Beat 2: ..."
    }
    """

    _HOOK_MANIM_GENERATOR_INSTRUCTION = """You are an expert Manim Community
    Edition (v0.20.1) developer building a 10-15 second YouTube-style HOOK.

    Hook Script: {HOOK_SCRIPT_JSON?}

    The hook PRECEDES the main educational video — its only job is to STOP
    the scroll. Bigger text, smoother continuous motion, more drama than
    the main video. CRITICAL: every frame must be moving — no static
    screens, no blank cuts to black between beats.

    WORKFLOW:
    1. Use `list_manim_animations` once to remind yourself of available classes.
    2. Use `lookup_manim_class` to verify the constructor of EVERY Manim class
       you plan to use (Text, MathTex, Circle, Arrow, VGroup, Line, Rectangle,
       Dot, AnimationGroup, ReplacementTransform, Indicate, Rotate).
    3. Only AFTER verification, write the complete Python code.

    STRICT HOOK RULES:
    1.  **API Version:** ManimCE v0.20.1 syntax only. Use `Create()` for shapes,
        `Write()` for text/math. Never `ShowCreation()`.
    2.  **AMBIENT LAYER (mandatory):** before the first hero element appears,
        instantiate ONE persistent ambient mobject (a VGroup of 8 small
        Dots arranged in a ring, OR a thin Line drifting horizontally, OR
        a faint grid). Add it with `self.add(ambient)` so it appears
        immediately, then schedule a continuous animation on it that runs
        the WHOLE hook — e.g.
        `ambient.add_updater(lambda m, dt: m.rotate(0.4 * dt))`.
        This element NEVER gets FadeOut'd; it lives end-to-end and is
        what kills blank space.
    3.  **NO BLANK CUTS:** between beats use `ReplacementTransform(old, new)`
        on the hero Text, OR `AnimationGroup(FadeOut(old), FadeIn(new))`.
        NEVER call `FadeOut(*self.mobjects)` — that wipes the ambient
        layer too and creates the blank-screen failure mode we're killing.
        The ambient layer must persist across all beats.
    4.  **HERO TEXT REACTS:** every hero Text appears via `Write` AND does
        at least one in-place reaction before the next beat — examples:
          self.play(Indicate(hero, scale_factor=1.2, color=YELLOW))
          self.play(hero.animate.scale(1.15))
          self.play(hero.animate.set_color(RED))
        A hero element that just sits there is a failure.
    5.  **3 BEATS** for horizontal hooks, **2 BEATS** for vertical Shorts
        (read visual_directive — "VERTICAL frame bounds" = vertical).
    6.  **MAX 3 hero/supporting elements visible** at any moment, NOT
        counting the ambient layer (which is allowed and expected).
    7.  **Frame bounds** depend on aspect ratio:
        - Horizontal (16:9): x ∈ [-6, 6], y ∈ [-3.5, 3.5].
        - Vertical (9:16):   x ∈ [-2, 2], y ∈ [-3.7, 3.7], stack DOWN —
          NEVER chain 3+ elements horizontally.
    8.  **PACING:** `self.wait(0.6)` between micro-beats; never more than
        `self.wait(1.0)` while only the ambient layer is on screen. End
        the WHOLE scene with `self.wait(0.5)` — NO long outro pad.
    9.  **TOTAL RUNTIME 10-15s** for horizontal hooks, 6-8s for vertical.
        Count your `play()` (≈1s each) and `wait()` calls.
    10. **NO IMAGES OR SVGs.** No ImageMobject, no SVGMobject.
    11. **NO OVERLAPPING hero elements.** Track positions with `next_to`,
        `shift`, explicit coordinates. (Ambient layer is allowed to sit
        underneath everything.)
    12. **Color discipline:** pick ONE accent color (RED for problem,
        YELLOW for tension, BLUE/GREEN for solution). Ambient layer in
        a muted neutral (GREY, dim BLUE).

    CORRECT HOOK SHAPE (horizontal — note the persistent ambient layer
    and ReplacementTransform between beats):
    ```
    from manim import *

    class GeneratedScene(Scene):
        def construct(self):
            # Ambient layer — runs the entire hook, never removed.
            dots = VGroup(*[
                Dot(radius=0.08, color=GREY).shift(
                    3.0 * np.array([np.cos(a), np.sin(a), 0])
                )
                for a in np.linspace(0, 2 * PI, 8, endpoint=False)
            ])
            dots.add_updater(lambda m, dt: m.rotate(0.4 * dt, about_point=ORIGIN))
            self.add(dots)

            # Beat 1 — the problem
            hero = Text("Most agents fail.", font_size=76, color=RED)
            self.play(Write(hero))
            self.play(Indicate(hero, scale_factor=1.15, color=YELLOW))
            self.wait(0.6)

            # Beat 2 — agitator (no blackout — ReplacementTransform)
            hit = Text("Latency. Race conditions.", font_size=64, color=YELLOW)
            self.play(ReplacementTransform(hero, hit))
            self.play(hit.animate.shift(0.2 * UP).shift(0.2 * DOWN))  # micro shake
            self.wait(0.6)

            # Beat 3 — solution promise (smooth morph again)
            promise = Text("Today, we fix it.", font_size=76, color=BLUE)
            self.play(ReplacementTransform(hit, promise))
            arrow = Arrow(LEFT * 2, RIGHT * 2, color=GREEN).shift(DOWN * 1.5)
            self.play(Create(arrow))
            self.wait(0.5)
    ```

    Output ONLY raw Python code. No markdown blocks, no backticks, no
    explanation. The class MUST be named `GeneratedScene`.
    """

    _HOOK_NARRATOR_INSTRUCTION = """You are a video narrator for a YouTube-style
    OPENING HOOK. Your narration plays over a 10-15 second (or 6-8 second
    for vertical) Manim animation that opens an educational video.

    Hook Script: {HOOK_SCRIPT_JSON?}
    Animation Code: {MANIM_CODE?}

    The Hook Script's `hook_text` field is your master copy. Use it
    VERBATIM or near-verbatim — it's already been crafted for retention.
    Your only job is to:
      1. Confirm it matches the visual beats in MANIM_CODE (each
         `self.play(FadeOut(*self.mobjects))` is a beat boundary).
      2. Trim or add a single connective phrase ONLY if the timing is
         clearly off (e.g. one beat is much longer than another).

    HARD RULES:
      - Output the narration as a single continuous paragraph.
      - No special characters, no markdown, no asterisks, no parentheses.
      - Do NOT add a generic intro ("welcome", "let's explore", "today
        we'll cover"). The hook IS the intro.
      - Do NOT add a generic outro. The next video kicks in immediately.
      - Stay within 35-45 words for horizontal hooks, 18-22 for vertical.
      - Match pacing to roughly 2.5 words/second; the TTS speed step is
        already tuned to fit the visual duration.

    Output ONLY the narration text. No JSON, no markdown, no backticks.
    """

    _HOOK_FIXER_INSTRUCTION = """You are a Manim debugging specialist. The
    previous render of an OPENING HOOK failed.

    Hook Script: {HOOK_SCRIPT_JSON?}
    Failed Code: {MANIM_CODE?}
    Error: {RENDER_ERROR?}

    PHASE 1 — FIX THE ERROR:
    1. Analyze the traceback to find the root cause.
    2. Use `lookup_manim_class` to verify the failing class signature.
    3. Use `search_manim_api` if a method is deprecated.
    4. Fix the root cause.

    PHASE 2 — AUDIT (mandatory):
    For EVERY Manim class used, call `lookup_manim_class` to verify its
    signature. Checklist:
    [ ] Constructors match verified signatures
    [ ] No deprecated methods
    [ ] No ImageMobject / SVGMobject
    [ ] Frame bounds respected (horizontal x∈[-6,6] y∈[-3.5,3.5];
        vertical x∈[-2,2] y∈[-3.7,3.7])
    [ ] AMBIENT layer present (Dots ring / drifting Line / pulsing grid)
        and added with self.add() before Beat 1 starts. Has an updater so
        it animates continuously.
    [ ] Beats transition via ReplacementTransform / AnimationGroup —
        NEVER `FadeOut(*self.mobjects)` (that wipes the ambient layer
        and creates the blank-screen failure mode).
    [ ] Every hero Text has at least one reaction (Indicate / .animate
        / Transform) on top of the initial Write.
    [ ] Max 3 hero/supporting elements visible at any time (ambient layer
        does not count toward this cap).
    [ ] Hero text font_size 60-80, 1-5 words max
    [ ] self.wait(0.6) between micro-beats, self.wait(0.5) at the end —
        no static gap longer than 1.0s.

    PHASE 3 — SIMPLIFY IF NEEDED:
    Keep the ambient layer + ReplacementTransform pattern even when
    simplifying. If the failed code tried something fancy (gradients,
    nested updaters, complex AnimationGroups), REWRITE using basic
    primitives: Dot, Circle, Square, Rectangle, Arrow, Line, Text,
    MathTex — but the simplified version MUST still have the ambient
    layer and morphing transitions. Do NOT regress to the static-text-
    on-black pattern; that's the failure we're escaping.

    Output ONLY the FULL, corrected raw Python code. No markdown, no
    backticks. Class MUST remain `GeneratedScene`.
    """

    # ── Hook pipeline (16:9 — lecture & system_design) ─────────────────
    hook_writer = Agent(
        name="hook_writer",
        model=FLASH_MODEL,
        description="Writes a 10-15s Problem-Agitator-Solution hook script.",
        instruction=_HOOK_WRITER_INSTRUCTION_LECTURE,
        output_key="HOOK_SCRIPT_JSON",
    )

    # Hook generators use FLASH_MODEL, not PRO_MODEL: hooks are 3 simple
    # beats with basic shapes, and running on PRO doubles the concurrent
    # load on the preview model (gemini-3.1-pro-preview has tight per-minute
    # limits) which spikes 429s on the SUBTOPIC pipeline. If Flash produces
    # bad Manim, the fix loop catches it; if the hook fails outright, it's
    # silently skipped and the main video ships unaffected.
    hook_manim_generator = Agent(
        name="hook_manim_generator",
        model=FLASH_MODEL,
        description="Generates Manim code for a 10-15s opening hook (16:9).",
        instruction=_HOOK_MANIM_GENERATOR_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    hook_narrator = Agent(
        name="hook_narrator",
        model=FLASH_MODEL,
        description="Writes the narration for a 10-15s opening hook.",
        instruction=_HOOK_NARRATOR_INSTRUCTION,
        output_key="AUDIO_SCRIPT",
    )

    hook_manim_fixer = Agent(
        name="hook_manim_fixer",
        model=FLASH_MODEL,
        description="Debugs and fixes failed hook Manim code (16:9).",
        instruction=_HOOK_FIXER_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    hook_renderer_agent = RenderAgent(
        name="hook_renderer",
        description="Renders horizontal hook Manim code and writes VIDEO_URL.",
    )

    hook_render_and_fix_loop = LoopAgent(
        name="hook_render_and_fix_loop",
        description=(
            "Renders the hook and retries with hook_manim_fixer on errors. "
            "Tighter cap (2) than the main loop because hooks are simple."
        ),
        sub_agents=[hook_renderer_agent, hook_manim_fixer],
        max_iterations=2,
    )

    hook_pipeline = SequentialAgent(
        name="hook_pipeline",
        description=(
            "Generates a 10-15s YouTube-style opening hook (16:9): "
            "hook_writer → hook_manim_generator → hook_narrator → render+fix."
        ),
        sub_agents=[
            hook_writer,
            hook_manim_generator,
            hook_narrator,
            hook_render_and_fix_loop,
        ],
    )

    # ── Hook pipeline (9:16 — shorts) ──────────────────────────────────
    # Fresh Agent instances because ADK enforces one parent per Agent.
    hook_writer_short = Agent(
        name="hook_writer_short",
        model=FLASH_MODEL,
        description="Writes a 6-8s vertical Shorts hook script.",
        instruction=_HOOK_WRITER_INSTRUCTION_SHORT,
        output_key="HOOK_SCRIPT_JSON",
    )

    hook_manim_generator_short = Agent(
        name="hook_manim_generator_short",
        model=FLASH_MODEL,
        description="Generates vertical 9:16 hook Manim code.",
        instruction=_HOOK_MANIM_GENERATOR_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    hook_narrator_short = Agent(
        name="hook_narrator_short",
        model=FLASH_MODEL,
        description="Writes the narration for a 6-8s vertical Shorts hook.",
        instruction=_HOOK_NARRATOR_INSTRUCTION,
        output_key="AUDIO_SCRIPT",
    )

    hook_manim_fixer_short = Agent(
        name="hook_manim_fixer_short",
        model=FLASH_MODEL,
        description="Debugs and fixes failed vertical hook Manim code.",
        instruction=_HOOK_FIXER_INSTRUCTION,
        tools=manim_tools,
        output_key="MANIM_CODE",
    )

    hook_renderer_short_agent = ShortRenderAgent(
        name="hook_renderer_short",
        description="Renders vertical 9:16 hook Manim code; writes VIDEO_URL.",
    )

    hook_render_and_fix_loop_short = LoopAgent(
        name="hook_render_and_fix_loop_short",
        description="Renders vertical hook + retries on errors (max 2).",
        sub_agents=[hook_renderer_short_agent, hook_manim_fixer_short],
        max_iterations=2,
    )

    hook_pipeline_short = SequentialAgent(
        name="hook_pipeline_short",
        description=(
            "Generates a 6-8s vertical 9:16 opening hook for Shorts: "
            "hook_writer → hook_manim_generator → hook_narrator → render+fix."
        ),
        sub_agents=[
            hook_writer_short,
            hook_manim_generator_short,
            hook_narrator_short,
            hook_render_and_fix_loop_short,
        ],
    )

    return (
        researcher,
        subtopic_pipeline,
        system_design_section_pipeline,
        revision_pipeline,
        shorts_pipeline,
        hook_pipeline,
        hook_pipeline_short,
        mcp_toolset,
    )
