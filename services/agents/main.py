"""Agent service: research endpoint + streaming subtopic endpoint."""
import asyncio
import json, re, logging, time, warnings

# authlib.deprecate calls simplefilter("always") at module level, overriding
# any prior filter. Import it first, then re-apply our ignore filter so it
# takes priority before the rest of the import chain triggers warnings.
import authlib.deprecate  # noqa: E402
warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=FutureWarning)

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from agent import create_agents
from db import (
    close_db,
    finalize_if_all_done,
    get_chapter_artifacts,
    init_db,
    set_hook_video_url,
    update_hook_stage,
    update_subtopic_stage,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sketchmind-agents")

# Suppress noisy ADK/Gemini library logs
logging.getLogger("google_adk").setLevel(logging.ERROR)
logging.getLogger("google_genai").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Build agents and MCP toolset once at startup, reuse for every request.

    Previously each /research and /process-subtopic call spawned its own MCP
    subprocess (~1-2s setup tax) and re-loaded the Manim API tools. With pooling,
    every request reads agent + toolset from app.state. Saves the spawn cost on
    every call and keeps the lru_cache in manim_api_server.py warm across all
    subtopics that hit the same agents instance.

    Also opens the DB pool used by /process-subtopic-task to write per-stage
    progress that the API's WebSocket reads.
    """
    (
        researcher,
        subtopic_pipeline,
        system_design_section_pipeline,
        revision_pipeline,
        shorts_pipeline,
        hook_pipeline,
        hook_pipeline_short,
        mcp_toolset,
    ) = await create_agents()
    app.state.researcher = researcher
    app.state.subtopic_pipeline = subtopic_pipeline
    app.state.system_design_section_pipeline = system_design_section_pipeline
    app.state.revision_pipeline = revision_pipeline
    app.state.shorts_pipeline = shorts_pipeline
    app.state.hook_pipeline = hook_pipeline
    app.state.hook_pipeline_short = hook_pipeline_short
    app.state.mcp_toolset = mcp_toolset
    await init_db()
    logger.info("Agents service warmed up: MCP toolset, agent graph, DB pool ready")
    try:
        yield
    finally:
        await mcp_toolset.close()
        await close_db()


app = FastAPI(title="SketchMind Agents", lifespan=lifespan)

# Map ADK agent names to user-friendly stage descriptions
AGENT_STAGES = {
    "scriptwriter": {"stage": "scripting", "message": "Writing video script..."},
    "manim_generator": {"stage": "coding", "message": "Generating animation code..."},
    "narrator": {"stage": "narrating", "message": "Writing narration..."},
    "renderer": {"stage": "rendering", "message": "Rendering video..."},
    "manim_fixer": {"stage": "fixing", "message": "Fixing code, retrying render..."},
    # System-design pipeline agents (fresh per-pipeline instances — ADK enforces
    # one parent per Agent, so they have suffixed names but the same UI stage).
    "scriptwriter_section": {"stage": "scripting", "message": "Writing section script..."},
    "manim_generator_section": {"stage": "coding", "message": "Generating section animation code..."},
    "narrator_section": {"stage": "narrating", "message": "Writing narration..."},
    "renderer_section": {"stage": "rendering", "message": "Rendering video..."},
    "manim_fixer_section": {"stage": "fixing", "message": "Fixing code, retrying render..."},
    # Revision pipeline — applying user feedback to a previously-rendered chapter.
    "manim_editor": {"stage": "editing", "message": "Applying your feedback..."},
    "narrator_revision": {"stage": "narrating", "message": "Updating narration..."},
    "renderer_revision": {"stage": "rendering", "message": "Re-rendering video..."},
    "manim_fixer_revision": {"stage": "fixing", "message": "Fixing revised code..."},
    # Shorts pipeline — single 50-58s vertical (9:16) Manim short per topic.
    # Reuses the bare `renderer` author name via ShortRenderAgent so the
    # existing rendering stage label works without a new entry.
    "shorts_scriptwriter": {"stage": "scripting", "message": "Picking the surprising fact..."},
    "shorts_manim_generator": {"stage": "coding", "message": "Generating vertical animation code..."},
    "shorts_narrator": {"stage": "narrating", "message": "Writing punchy narration..."},
    "shorts_manim_fixer": {"stage": "fixing", "message": "Fixing code, retrying render..."},
    # Hook pipeline — short YouTube-style opener prepended to the main video.
    # Both 16:9 and 9:16 variants share these author names via separate Agent
    # instances so the same UI label fires for both.
    "hook_writer": {"stage": "scripting", "message": "Crafting your hook..."},
    "hook_writer_short": {"stage": "scripting", "message": "Crafting your hook..."},
    "hook_manim_generator": {"stage": "coding", "message": "Animating your hook..."},
    "hook_manim_generator_short": {"stage": "coding", "message": "Animating your hook..."},
    "hook_narrator": {"stage": "narrating", "message": "Voicing your hook..."},
    "hook_narrator_short": {"stage": "narrating", "message": "Voicing your hook..."},
    "hook_renderer": {"stage": "rendering", "message": "Rendering your hook..."},
    "hook_renderer_short": {"stage": "rendering", "message": "Rendering your hook..."},
    "hook_manim_fixer": {"stage": "fixing", "message": "Fixing hook code, retrying..."},
    "hook_manim_fixer_short": {"stage": "fixing", "message": "Fixing hook code, retrying..."},
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_video_url(text: str) -> str | None:
    # Last-resort fallback: pull a video URL out of an agent's free-form
    # text when the structured tool response is missing. Anchored to the
    # direct-download URL form (`storage.googleapis.com/<bucket>/<path>`)
    # and explicitly rejects the JSON-API self-link form
    # (`storage.googleapis.com/storage/v1/b/<bucket>/o/<path>`) — LLMs
    # sometimes hallucinate the latter from their training data, and it
    # returns JSON metadata rather than the MP4 bytes, so <video> tags
    # silently fail.
    match = re.search(
        r'https://storage\.googleapis\.com/(?!storage/v1/)\S+\.mp4',
        text,
    )
    return match.group(0) if match else None


# ---------------------------------------------------------------------------
# POST /research — Phase 1: returns subtopic list
# ---------------------------------------------------------------------------

class ResearchRequest(BaseModel):
    topic: str


@app.post("/research")
async def research(req: ResearchRequest):
    """Run the researcher agent and return parsed subtopics."""
    researcher = app.state.researcher
    session_service = InMemorySessionService()
    runner = Runner(
        agent=researcher, app_name="sketchmind", session_service=session_service
    )
    session = await session_service.create_session(
        app_name="sketchmind", user_id="user"
    )

    logger.info(f"Research: topic={req.topic}")
    t0 = time.time()
    async for _ in runner.run_async(
        user_id="user",
        session_id=session.id,
        new_message=types.Content(
            role="user",
            parts=[types.Part.from_text(
                text=f"Create an educational video explaining: {req.topic}"
            )],
        ),
    ):
        pass
    logger.info(f"Research completed in {time.time() - t0:.1f}s")

    state = (await session_service.get_session(
        app_name="sketchmind", user_id="user", session_id=session.id
    )).state
    raw = state.get("CURRICULUM_JSON", "[]")
    logger.info(f"CURRICULUM_JSON: {str(raw)[:500]}")

    if isinstance(raw, str):
        # Escape bare backslashes that aren't valid JSON escapes (e.g. LaTeX
        # like \sin, \theta, \frac that the LLM puts in key_formulas).
        fixed = re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', raw)
        try:
            subtopics = json.loads(fixed)
        except json.JSONDecodeError:
            m = re.search(r'\[.*\]', fixed, re.DOTALL)
            try:
                subtopics = json.loads(m.group(0)) if m else []
            except (json.JSONDecodeError, AttributeError):
                subtopics = []
    else:
        subtopics = raw

    if not isinstance(subtopics, list) or len(subtopics) == 0:
        return {"status": "error", "error": "No subtopics generated", "subtopics": []}

    return {"status": "ok", "subtopics": subtopics}



# ---------------------------------------------------------------------------
# POST /process-subtopic — Phase 2: streams stage updates as NDJSON
# ---------------------------------------------------------------------------

class SubtopicRequest(BaseModel):
    subtopic_data: dict
    index: int = 0


@app.post("/process-subtopic")
async def process_subtopic(req: SubtopicRequest):
    """Process a single subtopic. Streams NDJSON lines with stage updates,
    ending with a final line containing video_url or error."""
    title = req.subtopic_data.get("subtopic_title", f"Subtopic {req.index + 1}")

    async def event_stream():
        # Emit initial stage
        yield json.dumps({"stage": "starting", "message": f"Processing: {title}"}) + "\n"

        # Reuse the agent + MCP toolset built once at startup. ADK Agents are
        # stateless config; per-request runtime state lives in InvocationContext.
        subtopic_pipeline = app.state.subtopic_pipeline
        try:
            session_service = InMemorySessionService()
            runner = Runner(
                agent=subtopic_pipeline,
                app_name="sketchmind",
                session_service=session_service,
            )
            session = await session_service.create_session(
                app_name="sketchmind", user_id="user"
            )
            session.state["SUBTOPIC_DATA"] = json.dumps(req.subtopic_data)

            final_text = ""
            video_url = None
            last_stage = None
            stage_start = time.time()
            pipeline_start = stage_start

            async for event in runner.run_async(
                user_id="user",
                session_id=session.id,
                new_message=types.Content(
                    role="user",
                    parts=[types.Part.from_text(
                        text=f"Create an educational video about: {title}"
                    )],
                ),
            ):
                # Emit stage changes based on which agent is active
                author = getattr(event, "author", "")
                if author in AGENT_STAGES and author != last_stage:
                    now = time.time()
                    if last_stage:
                        logger.info(f"[Subtopic {req.index}] {last_stage} took {now - stage_start:.1f}s")
                    stage_start = now
                    last_stage = author
                    yield json.dumps(AGENT_STAGES[author]) + "\n"

                # Capture video URL from function responses
                if hasattr(event, "content") and event.content:
                    for part in (event.content.parts or []):
                        if hasattr(part, "text") and part.text:
                            final_text = part.text
                        if hasattr(part, "function_response") and part.function_response:
                            resp = part.function_response.response
                            if isinstance(resp, dict) and resp.get("video_url"):
                                video_url = resp["video_url"]

            # Fallback: check session state
            if not video_url:
                state = (await session_service.get_session(
                    app_name="sketchmind", user_id="user", session_id=session.id
                )).state
                # VIDEO_URL is set directly by the deterministic RenderAgent on success.
                direct = state.get("VIDEO_URL")
                if direct:
                    video_url = str(direct)
                if not video_url:
                    for key in ["RENDER_ERROR", "RENDER_RESULT"]:
                        val = state.get(key, "")
                        if val:
                            video_url = _extract_video_url(str(val))
                            if video_url:
                                break
                if not video_url and final_text:
                    video_url = _extract_video_url(final_text)

            # Log final stage timing
            if last_stage:
                logger.info(f"[Subtopic {req.index}] {last_stage} took {time.time() - stage_start:.1f}s")
            logger.info(f"[Subtopic {req.index}] Total pipeline: {time.time() - pipeline_start:.1f}s — {'success' if video_url else 'failed'}")

            # Final result line
            yield json.dumps({
                "stage": "completed" if video_url else "failed",
                "subtopic_title": title,
                "video_url": video_url,
                "index": req.index,
                "error": None if video_url else "No video produced",
            }) + "\n"

        except Exception as e:
            logger.error(f"Subtopic [{req.index}] '{title}' failed: {e}")
            yield json.dumps({
                "stage": "failed",
                "subtopic_title": title,
                "video_url": None,
                "index": req.index,
                "error": str(e),
            }) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


# ---------------------------------------------------------------------------
# POST /process-subtopic-task — Cloud Tasks target. Writes stage updates to DB.
# ---------------------------------------------------------------------------

class SubtopicTaskRequest(BaseModel):
    video_id: str
    subtopic_data: dict
    index: int = 0


@app.post("/process-subtopic-task")
async def process_subtopic_task(req: SubtopicTaskRequest):
    """Process one subtopic end-to-end. Writes per-stage progress to the
    `videos` table (read by the API's WebSocket). On the last sibling to
    settle, also finalizes the parent and writes search_history.

    Returns 200 on success, 500 on internal error so Cloud Tasks retries.
    """
    title = req.subtopic_data.get("subtopic_title", f"Subtopic {req.index + 1}")
    user_id = req.subtopic_data.get("user_id")
    parent_topic = req.subtopic_data.get("topic", title)

    logger.info(
        "[task] video_id=%s index=%d title=%r start",
        req.video_id, req.index, title,
    )

    try:
        await update_subtopic_stage(
            req.video_id, req.index, "starting", f"Processing: {title}",
        )

        # Dispatch to the right pipeline based on `mode`. Default ('lecture')
        # uses the unchanged subtopic_pipeline; 'system_design' routes to the
        # longer-form pipeline that pre-renders an architecture SVG and
        # produces a 2-3 min section.
        mode = req.subtopic_data.get("mode", "lecture")
        if mode == "system_design":
            pipeline = app.state.system_design_section_pipeline
            logger.info(
                "[task] video_id=%s index=%d using system_design pipeline (kind=%s)",
                req.video_id, req.index, req.subtopic_data.get("section_kind"),
            )
        elif mode == "shorts":
            pipeline = app.state.shorts_pipeline
            logger.info(
                "[task] video_id=%s index=%d using shorts pipeline (vertical 9:16)",
                req.video_id, req.index,
            )
        else:
            pipeline = app.state.subtopic_pipeline

        session_service = InMemorySessionService()
        runner = Runner(
            agent=pipeline,
            app_name="sketchmind",
            session_service=session_service,
        )
        # Drop user_id/topic before handing to the agent — they're our
        # metadata, not part of the subtopic prompt.
        agent_subtopic_data = {
            k: v for k, v in req.subtopic_data.items()
            if k not in ("user_id", "topic")
        }
        # Pass initial state at session creation rather than mutating
        # `session.state` after the fact. The latter is unreliable for
        # BaseAgents that read state mid-pipeline — direct mutation
        # doesn't always propagate through ADK's per-agent state-delta
        # bookkeeping. Initial state IS reliable.
        initial_state = {
            "SUBTOPIC_DATA": json.dumps(agent_subtopic_data),
        }
        session = await session_service.create_session(
            app_name="sketchmind", user_id="user", state=initial_state,
        )

        final_text = ""
        video_url = None
        last_stage = None
        stage_start = time.time()
        pipeline_start = stage_start

        async for event in runner.run_async(
            user_id="user",
            session_id=session.id,
            new_message=types.Content(
                role="user",
                parts=[types.Part.from_text(
                    text=f"Create an educational video about: {title}"
                )],
            ),
        ):
            author = getattr(event, "author", "")
            if author in AGENT_STAGES and author != last_stage:
                now = time.time()
                if last_stage:
                    logger.info(
                        "[task] video_id=%s index=%d stage=%s took %.1fs",
                        req.video_id, req.index, last_stage, now - stage_start,
                    )
                stage_start = now
                last_stage = author
                stage_info = AGENT_STAGES[author]
                await update_subtopic_stage(
                    req.video_id, req.index,
                    stage_info["stage"], stage_info["message"],
                )

            if hasattr(event, "content") and event.content:
                for part in (event.content.parts or []):
                    if hasattr(part, "text") and part.text:
                        final_text = part.text
                    if hasattr(part, "function_response") and part.function_response:
                        resp = part.function_response.response
                        if isinstance(resp, dict) and resp.get("video_url"):
                            video_url = resp["video_url"]

        # Always pull final session state — we want MANIM_CODE +
        # AUDIO_SCRIPT regardless of whether the loop already captured the
        # video_url, so the editor flow can revise this chapter later.
        state = (await session_service.get_session(
            app_name="sketchmind", user_id="user", session_id=session.id,
        )).state
        manim_code = state.get("MANIM_CODE") or None
        audio_script = state.get("AUDIO_SCRIPT") or None

        if not video_url:
            direct = state.get("VIDEO_URL")
            if direct:
                video_url = str(direct)
            if not video_url:
                for key in ["RENDER_ERROR", "RENDER_RESULT"]:
                    val = state.get(key, "")
                    if val:
                        video_url = _extract_video_url(str(val))
                        if video_url:
                            break
            if not video_url and final_text:
                video_url = _extract_video_url(final_text)

        if last_stage:
            logger.info(
                "[task] video_id=%s index=%d stage=%s took %.1fs",
                req.video_id, req.index, last_stage, time.time() - stage_start,
            )
        logger.info(
            "[task] video_id=%s index=%d total=%.1fs %s",
            req.video_id, req.index, time.time() - pipeline_start,
            "success" if video_url else "failed",
        )

        if video_url:
            await update_subtopic_stage(
                req.video_id, req.index,
                "completed", "Video ready", video_url=video_url,
                manim_code=manim_code, audio_script=audio_script,
            )
        else:
            await update_subtopic_stage(
                req.video_id, req.index,
                "failed", "No video produced", error="No video produced",
                manim_code=manim_code, audio_script=audio_script,
            )

        await finalize_if_all_done(req.video_id, user_id, parent_topic)
        # Hook generation is now enqueued from the API service in parallel
        # with subtopic tasks (see enqueue_hook_task in services/api/main.py),
        # so there's no post-finalize trigger here. Roomy quotas on
        # gemini-2.5-flash make the parallel fan-out safe.

        return {
            "status": "ok",
            "video_url": video_url,
            "index": req.index,
        }

    except Exception as exc:
        logger.exception(
            "[task] video_id=%s index=%d failed: %s",
            req.video_id, req.index, exc,
        )
        # Persist failure so the WebSocket sees it, then 500 so Cloud Tasks
        # retries up to max_attempts; the final failed UPDATE will stick.
        try:
            await update_subtopic_stage(
                req.video_id, req.index,
                "failed", "Processing failed", error=str(exc),
            )
            await finalize_if_all_done(req.video_id, user_id, parent_topic)
        except Exception:
            logger.exception("Failed to record subtopic failure")
        raise HTTPException(status_code=500, detail=str(exc))


# ---------------------------------------------------------------------------
# POST /process-revision-task — Cloud Tasks target for chapter revisions.
# Applies user feedback to an existing chapter's MANIM_CODE, re-narrates,
# re-renders, and re-stitches the parent.
# ---------------------------------------------------------------------------


class RevisionTaskRequest(BaseModel):
    parent_id: str
    index: int
    feedback: str
    subtopic_data: dict | None = None


@app.post("/process-revision-task")
async def process_revision_task(req: RevisionTaskRequest):
    """Re-render one chapter from user feedback.

    Pulls the existing manim_code + audio_script from the videos table,
    runs the revision_pipeline (editor → narrate → render+fix), then
    invokes the parent-finalize path so /compose re-stitches the long-form
    MP4. Returns 200 on success, 500 (Cloud Tasks retry) on internal error.
    """
    user_id = (req.subtopic_data or {}).get("user_id")
    parent_topic = (req.subtopic_data or {}).get("topic", "")

    chapter = await get_chapter_artifacts(req.parent_id, req.index)
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    if not chapter.get("manim_code"):
        raise HTTPException(
            status_code=400,
            detail="Chapter has no stored manim_code — cannot revise.",
        )

    title = chapter["subtopic_title"] or f"Chapter {req.index + 1}"
    logger.info(
        "[revise] parent_id=%s index=%d revision=%d feedback=%r",
        req.parent_id, req.index, chapter["revision"], req.feedback[:80],
    )

    try:
        await update_subtopic_stage(
            req.parent_id, req.index,
            "editing", "Applying your feedback...",
        )

        pipeline = app.state.revision_pipeline
        session_service = InMemorySessionService()
        runner = Runner(
            agent=pipeline,
            app_name="sketchmind",
            session_service=session_service,
        )
        session = await session_service.create_session(
            app_name="sketchmind", user_id="user",
        )

        # Build SUBTOPIC_DATA from the row + any extras the API forwarded
        # (the editor + narrator prompts both read this).
        sub_data = {
            "subtopic_title": chapter["subtopic_title"],
            "section_kind": chapter["section_kind"],
        }
        if req.subtopic_data:
            sub_data.update({
                k: v for k, v in req.subtopic_data.items()
                if k not in ("user_id", "topic")
            })
        session.state["SUBTOPIC_DATA"] = json.dumps(sub_data)
        session.state["EXISTING_MANIM_CODE"] = chapter["manim_code"]
        session.state["EXISTING_AUDIO_SCRIPT"] = chapter.get("audio_script") or ""
        session.state["USER_FEEDBACK"] = req.feedback

        final_text = ""
        video_url = None
        last_stage = None
        stage_start = time.time()
        pipeline_start = stage_start

        async for event in runner.run_async(
            user_id="user",
            session_id=session.id,
            new_message=types.Content(
                role="user",
                parts=[types.Part.from_text(
                    text=f"Revise the chapter '{title}' based on user feedback."
                )],
            ),
        ):
            author = getattr(event, "author", "")
            if author in AGENT_STAGES and author != last_stage:
                now = time.time()
                if last_stage:
                    logger.info(
                        "[revise] parent_id=%s index=%d stage=%s took %.1fs",
                        req.parent_id, req.index, last_stage, now - stage_start,
                    )
                stage_start = now
                last_stage = author
                stage_info = AGENT_STAGES[author]
                await update_subtopic_stage(
                    req.parent_id, req.index,
                    stage_info["stage"], stage_info["message"],
                )

            if hasattr(event, "content") and event.content:
                for part in (event.content.parts or []):
                    if hasattr(part, "text") and part.text:
                        final_text = part.text
                    if hasattr(part, "function_response") and part.function_response:
                        resp = part.function_response.response
                        if isinstance(resp, dict) and resp.get("video_url"):
                            video_url = resp["video_url"]

        # Pull MANIM_CODE + AUDIO_SCRIPT from final state for persistence,
        # plus a final fallback resolution for video_url.
        state = (await session_service.get_session(
            app_name="sketchmind", user_id="user", session_id=session.id,
        )).state
        new_manim_code = state.get("MANIM_CODE") or chapter["manim_code"]
        new_audio_script = state.get("AUDIO_SCRIPT") or chapter.get("audio_script")

        if not video_url:
            direct = state.get("VIDEO_URL")
            if direct:
                video_url = str(direct)
            if not video_url and final_text:
                video_url = _extract_video_url(final_text)

        logger.info(
            "[revise] parent_id=%s index=%d total=%.1fs %s",
            req.parent_id, req.index, time.time() - pipeline_start,
            "success" if video_url else "failed",
        )

        if video_url:
            await update_subtopic_stage(
                req.parent_id, req.index,
                "completed", "Revision applied",
                video_url=video_url,
                manim_code=new_manim_code,
                audio_script=new_audio_script,
                bump_revision=True,
            )
        else:
            await update_subtopic_stage(
                req.parent_id, req.index,
                "failed", "Revision render failed",
                error="No video produced from revision",
            )

        # Re-run parent finalization. The lock + status check inside
        # finalize_if_all_done means it correctly handles the re-entry:
        # the parent was already 'completed', so we have to flip it back
        # to 'processing' first so the finalize path will re-fire.
        if video_url:
            await _reopen_parent_for_revision(req.parent_id)
            await finalize_if_all_done(req.parent_id, user_id, parent_topic)

        return {
            "status": "ok",
            "video_url": video_url,
            "index": req.index,
            "revision": chapter["revision"] + 1 if video_url else chapter["revision"],
        }

    except Exception as exc:
        logger.exception(
            "[revise] parent_id=%s index=%d failed: %s",
            req.parent_id, req.index, exc,
        )
        try:
            await update_subtopic_stage(
                req.parent_id, req.index,
                "failed", "Revision failed", error=str(exc),
            )
        except Exception:
            logger.exception("Failed to record revision failure")
        raise HTTPException(status_code=500, detail=str(exc))


async def _reopen_parent_for_revision(parent_id: str) -> None:
    """Flip a previously-completed system-design parent back to 'processing'
    so finalize_if_all_done's status guard doesn't no-op the re-stitch."""
    from db import pool as _pool
    if _pool is None:
        return
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET status = 'processing', stage = 'stitching', "
            "       message = 'Re-stitching after revision...', "
            "       final_video_url = NULL "
            "WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )


# ---------------------------------------------------------------------------
# POST /generate-hook-task — Cloud Tasks target for the opening hook.
# Runs in parallel with subtopic processing. On success, writes
# `hook_video_url` + `hook_audio_script` to the parent row. On failure,
# writes hook_stage='failed' but does NOT fail the parent video — the hook
# is best-effort, the main video still ships.
# ---------------------------------------------------------------------------


class HookTaskRequest(BaseModel):
    video_id: str
    topic: str
    mode: str = "lecture"  # lecture | system_design | shorts
    curriculum_summary: str | None = None  # optional CURRICULUM_JSON string


async def _run_hook_pipeline(
    video_id: str, topic: str, mode: str,
    curriculum_summary: str | None = None,
) -> str | None:
    """Run the hook agent pipeline end-to-end and persist the resulting URL.

    Returns the rendered hook MP4 URL on success, None on failure. Hook
    failures are logged + persisted but never re-raise — the caller should
    treat the hook as best-effort. Used by both the (now-deferred)
    /generate-hook-task HTTP entrypoint AND the post-finalize trigger that
    fires this serially after the main subtopic pipeline completes.
    """
    logger.info(
        "[hook] video_id=%s mode=%s topic=%r start",
        video_id, mode, topic[:80],
    )

    try:
        await update_hook_stage(video_id, "starting", "Crafting your hook...")

        if mode == "shorts":
            pipeline = app.state.hook_pipeline_short
        else:
            pipeline = app.state.hook_pipeline

        session_service = InMemorySessionService()
        runner = Runner(
            agent=pipeline,
            app_name="sketchmind",
            session_service=session_service,
        )
        initial_state = {
            "TOPIC": topic,
            "CURRICULUM_JSON": curriculum_summary or "",
            "HOOK_MODE": mode,
        }
        session = await session_service.create_session(
            app_name="sketchmind", user_id="user", state=initial_state,
        )

        final_text = ""
        video_url = None
        last_stage = None
        stage_start = time.time()
        pipeline_start = stage_start

        async for event in runner.run_async(
            user_id="user",
            session_id=session.id,
            new_message=types.Content(
                role="user",
                parts=[types.Part.from_text(
                    text=f"Write a YouTube-style opening hook for: {topic}"
                )],
            ),
        ):
            author = getattr(event, "author", "")
            if author in AGENT_STAGES and author != last_stage:
                now = time.time()
                if last_stage:
                    logger.info(
                        "[hook] video_id=%s stage=%s took %.1fs",
                        video_id, last_stage, now - stage_start,
                    )
                stage_start = now
                last_stage = author
                stage_info = AGENT_STAGES[author]
                await update_hook_stage(
                    video_id, stage_info["stage"], stage_info["message"],
                )

            if hasattr(event, "content") and event.content:
                for part in (event.content.parts or []):
                    if hasattr(part, "text") and part.text:
                        final_text = part.text
                    if hasattr(part, "function_response") and part.function_response:
                        resp = part.function_response.response
                        if isinstance(resp, dict) and resp.get("video_url"):
                            video_url = resp["video_url"]

        state = (await session_service.get_session(
            app_name="sketchmind", user_id="user", session_id=session.id,
        )).state
        audio_script = state.get("AUDIO_SCRIPT") or None

        if not video_url:
            direct = state.get("VIDEO_URL")
            if direct:
                video_url = str(direct)
            if not video_url:
                for key in ["RENDER_ERROR", "RENDER_RESULT"]:
                    val = state.get(key, "")
                    if val:
                        video_url = _extract_video_url(str(val))
                        if video_url:
                            break
            if not video_url and final_text:
                video_url = _extract_video_url(final_text)

        if last_stage:
            logger.info(
                "[hook] video_id=%s stage=%s took %.1fs",
                video_id, last_stage, time.time() - stage_start,
            )
        logger.info(
            "[hook] video_id=%s total=%.1fs %s",
            video_id, time.time() - pipeline_start,
            "success" if video_url else "failed",
        )

        if video_url:
            await set_hook_video_url(video_id, video_url, audio_script)
        else:
            await update_hook_stage(
                video_id, "failed",
                "Hook generation failed — main video unaffected",
            )

        return video_url

    except Exception as exc:
        # Hook is best-effort — log + persist failure, never re-raise.
        logger.exception(
            "[hook] video_id=%s failed: %s", video_id, exc,
        )
        try:
            await update_hook_stage(
                video_id, "failed",
                "Hook generation failed — main video unaffected",
            )
        except Exception:
            logger.exception("Failed to record hook failure")
        return None


@app.post("/generate-hook-task")
async def generate_hook_task(req: HookTaskRequest):
    """HTTP entrypoint — kept for back-compat with any caller still
    enqueueing via Cloud Tasks. The primary trigger is now the post-finalize
    asyncio.create_task fired from process_subtopic_task."""
    video_url = await _run_hook_pipeline(
        req.video_id, req.topic, req.mode, req.curriculum_summary,
    )
    return {
        "status": "ok" if video_url else "skipped",
        "hook_video_url": video_url,
    }


@app.get("/health")
async def health():
    return {"status": "ok", "agents": ["researcher", "subtopic_pipeline"]}
