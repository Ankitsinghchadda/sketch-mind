"""SketchMind API gateway — FastAPI service that orchestrates video generation."""

import asyncio
import json
import logging
import os
import warnings
from contextlib import asynccontextmanager

warnings.filterwarnings("ignore", category=UserWarning, module="vertexai")

import httpx
import google.auth.transport.requests
import google.oauth2.id_token
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from auth import (
    create_token,
    generate_id,
    get_current_user,
    is_admin_email,
    require_admin,
    verify_google_token,
)
from database import (
    add_search_history,
    append_path_topic,
    claim_path_slot,
    claim_video_slot,
    count_user_fresh_videos,
    count_user_paths,
    attach_session_to_path_topic,
    backfill_path_embeddings,
    check_path_outline_cache,
    check_semantic_cache,
    claim_path_youtube_publish_slot,
    claim_path_youtube_uploading,
    claim_youtube_publish_slot,
    claim_youtube_uploading,
    set_youtube_assets,
    set_path_final_video_url,
    set_path_outline,
    set_path_youtube_assets,
    find_active_session_by_topic,
    find_completed_parent_by_topic,
    get_chapter_artifacts,
    get_ordered_child_video_urls,
    get_parent_dossier,
    get_parent_outline,
    get_parent_topic,
    get_parent_video_type,
    get_path_outline,
    get_first_topic_hook_url,
    get_path_section_videos_in_order,
    get_path_youtube_state,
    get_path_youtube_state_by_id,
    get_quiz,
    get_session_status,
    get_session_topic_and_subtopics,
    get_youtube_state,
    has_outline,
    mark_path_youtube_failed,
    mark_path_youtube_published,
    mark_youtube_failed,
    mark_youtube_published,
    reopen_parent_for_retry,
    reset_subtopic_for_retry,
    save_quiz,
    set_final_video_url,
    set_parent_dossier,
    set_parent_outline,
    clear_user_history,
    create_learning_path,
    create_session,
    create_subtopic_record,
    delete_learning_path,
    delete_search_history,
    find_user_path_by_embedding,
    find_user_path_by_exact_title,
    get_all_videos,
    get_learning_path,
    get_user_history,
    get_user_paths,
    get_waitlist_entry_for_user,
    init_db,
    list_waitlist_entries,
    mark_failed,
    mark_path_topic_completed,
    reconcile_stale_history,
    update_session_stage,
    update_waitlist_status,
    upsert_google_user,
    upsert_waitlist_entry,
    WAITLIST_SOURCES,
    WAITLIST_STATUSES,
)
from cloud_tasks import (
    enqueue_hook_task,
    enqueue_path_youtube_publish_task,
    enqueue_revision_task,
    enqueue_subtopic_task,
    enqueue_youtube_publish_task,
)
import youtube_metadata
import youtube_publisher
from embeddings import (
    SYSTEM_DESIGN_SECTION_KINDS,
    generate_embedding,
    generate_path_outline,
    generate_quiz,
    generate_system_design_outline,
    generate_topic_dossier,
    normalize_topic,
)

logger = logging.getLogger(__name__)

AGENTS_URL = os.getenv("AGENTS_SERVICE_URL")

# ---------------------------------------------------------------------------
# Per-user lifetime quotas (admins are unlimited). Cached/in-flight hits
# don't consume quota — only fresh generations that actually run the
# agents+renderer pipeline count, since the goal is load protection.
# ---------------------------------------------------------------------------
EDUCATIONAL_QUOTA = int(os.getenv("EDUCATIONAL_QUOTA", "5"))
PATH_QUOTA = int(os.getenv("PATH_QUOTA", "2"))

# Quota enforcement is atomic: see `claim_video_slot` and `claim_path_slot`
# in database.py. They combine the count check with the INSERT under a
# per-user row lock so two concurrent POSTs can't both pass at count=N.
# /api/quota still uses count_user_fresh_videos / count_user_paths for the
# read-only "X of N used" indicator (race-free reads aren't required there).

# ---------------------------------------------------------------------------
# Service-to-service auth
# ---------------------------------------------------------------------------


def _get_auth_token(audience: str) -> str:
    auth_req = google.auth.transport.requests.Request()
    return google.oauth2.id_token.fetch_id_token(auth_req, audience)


def _auth_headers() -> dict:
    """Return Authorization header for Cloud Run service-to-service calls."""
    headers: dict[str, str] = {}
    if AGENTS_URL and "run.app" in AGENTS_URL:
        headers["Authorization"] = f"Bearer {_get_auth_token(AGENTS_URL)}"
    return headers


# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    await reconcile_stale_history()
    # Embed any pre-existing learning_paths so L2 fuzzy dedupe can see them.
    await backfill_path_embeddings(generate_embedding)
    yield


app = FastAPI(title="SketchMind API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------


class TopicRequest(BaseModel):
    topic: str


class ShortsTopicRequest(BaseModel):
    """POST body for /api/generate-shorts.

    Single 50-58s vertical (9:16) Manim video for YouTube Shorts /
    Instagram Reels / TikTok. The pipeline picks ONE surprising fact
    about the topic and animates it for mobile-first viewing — no
    research split, no compile step, no scene fan-out.
    """
    topic: str


class GoogleAuthRequest(BaseModel):
    id_token: str


class CreatePathRequest(BaseModel):
    title: str
    topics: list[str] = []


class AddPathTopicRequest(BaseModel):
    topic: str


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------


@app.post("/api/auth/google")
async def google_auth(req: GoogleAuthRequest):
    """Verify Google ID token, upsert user, return our JWT."""
    google_user = verify_google_token(req.id_token)
    is_admin = is_admin_email(google_user["email"])
    user = await upsert_google_user(
        user_id=generate_id(),
        google_id=google_user["google_id"],
        name=google_user["name"],
        email=google_user["email"],
        avatar_url=google_user["picture"],
        is_admin=is_admin,
    )
    token = create_token(user["id"], user["email"], user["name"], is_admin=is_admin)
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "name": user["name"],
            "email": user["email"],
            "avatar_url": user.get("avatar_url", ""),
            "is_admin": is_admin,
        },
    }


@app.get("/api/auth/me")
async def get_me(request: Request):
    """Return current user info from JWT."""
    payload = get_current_user(request)
    return {
        "id": payload["sub"],
        "name": payload["name"],
        "email": payload["email"],
        "is_admin": bool(payload.get("is_admin")),
    }


# ---------------------------------------------------------------------------
# Search history
# ---------------------------------------------------------------------------


@app.get("/api/history")
async def history(request: Request):
    """Return search history for the authenticated user."""
    user = get_current_user(request)
    return await get_user_history(user["sub"])


@app.delete("/api/history/{history_id}")
async def delete_history(history_id: str, request: Request):
    """Delete a single history entry."""
    user = get_current_user(request)
    deleted = await delete_search_history(history_id, user["sub"])
    if not deleted:
        raise HTTPException(status_code=404, detail="History entry not found")
    return {"ok": True}


@app.delete("/api/history")
async def clear_history(request: Request):
    """Delete all history for the authenticated user."""
    user = get_current_user(request)
    await clear_user_history(user["sub"])
    return {"ok": True}


# ---------------------------------------------------------------------------
# Learning paths
# ---------------------------------------------------------------------------


@app.get("/api/quota")
async def get_user_quota(request: Request):
    """Return the authed user's lifetime quota usage + caps.

    Frontend reads this on auth-load and after every successful submit
    to render an "X of N used" indicator and to gate the submit button
    once a cap is hit. Admins return unlimited=True so the UI knows to
    skip the indicator entirely.
    """
    user = get_current_user(request)
    if user.get("is_admin"):
        return {
            "is_admin": True,
            "unlimited": True,
            "educational_used": 0,
            "educational_limit": EDUCATIONAL_QUOTA,
            "path_used": 0,
            "path_limit": PATH_QUOTA,
        }
    educational_used = await count_user_fresh_videos(user["sub"])
    path_used = await count_user_paths(user["sub"])
    return {
        "is_admin": False,
        "unlimited": False,
        "educational_used": educational_used,
        "educational_limit": EDUCATIONAL_QUOTA,
        "path_used": path_used,
        "path_limit": PATH_QUOTA,
    }


# ---------------------------------------------------------------------------
# Waitlist — quota-exhausted users sign up for full access. Endpoint is open
# to any authed user; the actual decision/grant happens out-of-band by an
# admin via /api/admin/waitlist.
# ---------------------------------------------------------------------------


class WaitlistJoinRequest(BaseModel):
    source: str
    note: str | None = None


@app.post("/api/waitlist")
async def join_waitlist(req: WaitlistJoinRequest, request: Request):
    """Add (or update) the current user's waitlist entry. Idempotent."""
    user = get_current_user(request)
    if req.source not in WAITLIST_SOURCES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid source. Expected one of: {sorted(WAITLIST_SOURCES)}",
        )
    note = (req.note or "").strip() or None
    if note and len(note) > 2000:
        raise HTTPException(status_code=400, detail="note too long (max 2000 chars)")
    entry = await upsert_waitlist_entry(
        user_id=user["sub"], email=user.get("email", ""),
        source=req.source, note=note,
    )
    return _serialise_waitlist_entry(entry)


@app.get("/api/waitlist/me")
async def get_my_waitlist_entry(request: Request):
    """Return the current user's waitlist entry, or null if not on it."""
    user = get_current_user(request)
    entry = await get_waitlist_entry_for_user(user["sub"])
    return _serialise_waitlist_entry(entry) if entry else None


@app.get("/api/admin/waitlist")
async def admin_list_waitlist(request: Request):
    """Admin: list every waitlist entry, newest first."""
    user = get_current_user(request)
    require_admin(user)
    entries = await list_waitlist_entries()
    return [_serialise_waitlist_entry(e) for e in entries]


class WaitlistStatusUpdate(BaseModel):
    status: str


@app.post("/api/admin/waitlist/{entry_id}/status")
async def admin_update_waitlist_status(
    entry_id: str, req: WaitlistStatusUpdate, request: Request,
):
    """Admin: move a waitlist entry between pending/contacted/granted/declined."""
    user = get_current_user(request)
    require_admin(user)
    if req.status not in WAITLIST_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status. Expected one of: {sorted(WAITLIST_STATUSES)}",
        )
    updated = await update_waitlist_status(entry_id, req.status)
    if updated is None:
        raise HTTPException(status_code=404, detail="Waitlist entry not found")
    return _serialise_waitlist_entry(updated)


def _serialise_waitlist_entry(entry: dict) -> dict:
    """Coerce DB row to JSON — datetimes → ISO strings."""
    out = dict(entry)
    for k in ("created_at", "contacted_at"):
        v = out.get(k)
        if v is not None and hasattr(v, "isoformat"):
            out[k] = v.isoformat()
    return out


@app.post("/api/paths")
async def create_path(req: CreatePathRequest, request: Request):
    """Create a new learning path. If `topics` is empty, the AI breaks the
    title into a structured syllabus automatically.

    Layered to minimise LLM credits:
      L0 exact-title dedupe (SQL)        → return existing
      L1 embed once
      L2 fuzzy per-user dedupe (pgvector) → return existing
      L3 cross-user syllabus cache       → reuse topic list
      L4 generate_path_outline (Gemini)  → fresh syllabus
    """
    user = get_current_user(request)
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")

    # L0: exact-title dedupe, no LLM cost.
    existing_id = await find_user_path_by_exact_title(user["sub"], title)
    if existing_id:
        existing = await get_learning_path(existing_id, user["sub"])
        if existing:
            logger.info("Path dedupe (L0 exact): user=%s → %s", user["sub"], existing_id)
            return existing

    topics = [t.strip() for t in req.topics if t.strip()]

    # L1: embed once. L2: fuzzy per-user dedupe.
    embedding = await generate_embedding(title)
    existing_id = await find_user_path_by_embedding(user["sub"], embedding)
    if existing_id:
        existing = await get_learning_path(existing_id, user["sub"])
        if existing:
            logger.info("Path dedupe (L2 fuzzy): user=%s → %s", user["sub"], existing_id)
            return existing

    # The non-atomic quota check used to live here. We now defer the
    # check to claim_path_slot below, which combines count + insert under
    # a per-user row lock — two parallel POSTs can no longer both pass at
    # count=N. Outline generation (L3 cache lookup or L4 Gemini call) is
    # left outside the lock so we don't hold a transaction during the
    # slow LLM call; if the user later exceeds quota at insert time, we
    # 429 cleanly and the outline work is just discarded.
    if not topics:
        # L3: reuse another user's syllabus before falling back to Gemini.
        cached = await check_path_outline_cache(embedding)
        if cached:
            topics = cached
            logger.info("Path syllabus reused from cache (L3) for %r", title)
        else:
            try:
                topics = await generate_path_outline(title)
            except Exception as exc:
                logger.error("Path outline generation failed for %r: %s", title, exc)
                raise HTTPException(
                    status_code=500,
                    detail="Could not generate topics for this title. Try adding topics manually.",
                )
            if not topics:
                raise HTTPException(
                    status_code=500,
                    detail="AI returned no topics. Try a different title or add topics manually.",
                )

    if len(topics) > 20:
        raise HTTPException(status_code=400, detail="A path can have at most 20 topics")

    path_id = generate_id()
    if user.get("is_admin"):
        # Admins are unlimited — skip the lock, take the fast path.
        return await create_learning_path(
            path_id, user["sub"], title, topics, embedding=embedding,
        )
    result = await claim_path_slot(
        user["sub"], PATH_QUOTA, path_id, title, topics, embedding=embedding,
    )
    if result is None:
        raise HTTPException(
            status_code=429,
            detail=(
                f"You've used your {PATH_QUOTA} free learning paths. "
                "Existing paths still work — join the waitlist for full access."
            ),
        )
    return result


@app.post("/api/paths/{path_id}/topics")
async def add_path_topic(path_id: str, req: AddPathTopicRequest, request: Request):
    """Append a new topic to an existing learning path."""
    user = get_current_user(request)
    topic = req.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="topic is required")
    existing = await get_learning_path(path_id, user["sub"])
    if existing is None:
        raise HTTPException(status_code=404, detail="Path not found")
    if len(existing["topics"]) >= 20:
        raise HTTPException(status_code=400, detail="A path can have at most 20 topics")
    result = await append_path_topic(path_id, user["sub"], topic)
    return result or {"topics": existing["topics"]}


@app.get("/api/paths")
async def list_paths(request: Request):
    """List all learning paths for the authenticated user."""
    user = get_current_user(request)
    return await get_user_paths(user["sub"])


@app.get("/api/paths/{path_id}")
async def get_path(path_id: str, request: Request):
    """Get a single path with attached video data per topic."""
    user = get_current_user(request)
    path = await get_learning_path(path_id, user["sub"])
    if not path:
        raise HTTPException(status_code=404, detail="Path not found")
    return path


async def _kick_off_path_topic(
    path_id: str, user_id: str, index: int, topic_entry: dict,
    is_admin: bool = False,
) -> dict:
    """Internal helper: start (or attach cache for) one topic in a path.

    Returns a dict with status + session_id. Idempotent: if topic already has
    a session_id, returns it unchanged. Used for both the user-initiated
    start and the silent pre-fetch of the next topic.

    `is_admin` controls hook generation/exposure: admins get the opener hook
    rendered on the path detail page; non-admins get nothing (the hook pipeline
    is admin-only — see run_pipeline / /api/generate).
    """
    if topic_entry.get("session_id"):
        return {"status": "existing", "session_id": topic_entry["session_id"]}

    topic = topic_entry["topic"]

    # Fast-path: exact-text match against completed parents. Catches the common
    # case where two users share a path topic title verbatim (the L3 syllabus
    # cache copies titles unchanged), with zero LLM cost — no normalize, no
    # embedding. Falls through to the existing semantic cache on miss.
    exact_hit = await find_completed_parent_by_topic(topic)
    if exact_hit:
        await attach_session_to_path_topic(path_id, user_id, index, exact_hit["id"])
        return {
            "status": "cached",
            "session_id": exact_hit["id"],
            "videos": exact_hit["videos"],
            "hook_video_url": exact_hit.get("hook_video_url") if is_admin else None,
        }

    normalized = await normalize_topic(topic)
    embedding = await generate_embedding(normalized)

    cached = await check_semantic_cache(embedding)
    if cached:
        await attach_session_to_path_topic(path_id, user_id, index, cached["id"])
        return {
            "status": "cached",
            "session_id": cached["id"],
            "videos": cached["videos"],
            "hook_video_url": cached.get("hook_video_url") if is_admin else None,
        }

    # Reuse in-flight session for the same topic if one is running.
    in_flight = await find_active_session_by_topic(topic)
    if in_flight:
        await attach_session_to_path_topic(path_id, user_id, index, in_flight)
        return {"status": "processing", "session_id": in_flight}

    video_id = await create_session(topic, embedding)
    await attach_session_to_path_topic(path_id, user_id, index, video_id)

    # Pass user_id=None so the pipeline does NOT write to search_history.
    # Path-generated videos are already visible in the path roadmap; only
    # explicit single-topic searches from the home page belong in history.
    asyncio.create_task(
        run_pipeline(video_id, topic, user_id=None, is_admin=is_admin),
    )
    return {"status": "processing", "session_id": video_id}


async def _prefetch_next_topic(
    path_id: str, user_id: str, next_index: int, topic_entry: dict,
    is_admin: bool = False,
) -> None:
    """Silently start generation for the next topic. Errors are swallowed —
    pre-fetch is best-effort; the user will retry via Start if it failed."""
    try:
        await _kick_off_path_topic(
            path_id, user_id, next_index, topic_entry, is_admin=is_admin,
        )
    except Exception as exc:
        logger.warning(
            "Pre-fetch failed for path=%s index=%d: %s", path_id, next_index, exc,
        )


@app.post("/api/paths/{path_id}/start/{index}")
async def start_path_topic(path_id: str, index: int, request: Request):
    """Trigger video generation for the topic at the given index in the path.

    Also pre-fetches the next topic in the background so it's ready when the
    user advances. The pre-fetched topic stays locked in the UI; only its
    generation runs eagerly.
    """
    user = get_current_user(request)
    is_admin = bool(user.get("is_admin"))
    path = await get_learning_path(path_id, user["sub"])
    if not path:
        raise HTTPException(status_code=404, detail="Path not found")
    if index < 0 or index >= len(path["topics"]):
        raise HTTPException(status_code=400, detail="Invalid topic index")
    if index > path["current_index"]:
        raise HTTPException(status_code=403, detail="Previous topics must be completed first")

    result = await _kick_off_path_topic(
        path_id, user["sub"], index, path["topics"][index], is_admin=is_admin,
    )

    # 2-deep prefetch lookahead — N+1 and N+2 both kick off in parallel,
    # so by the time the user advances twice the second-next topic has had
    # plenty of head-start. Subsequent Starts re-trigger the same prefetch
    # but the session_id check below is a no-op once a session exists.
    for offset in (1, 2):
        nx = index + offset
        if (
            nx < len(path["topics"])
            and not path["topics"][nx].get("session_id")
        ):
            asyncio.create_task(_prefetch_next_topic(
                path_id, user["sub"], nx, path["topics"][nx], is_admin=is_admin,
            ))

    return result


@app.delete("/api/paths/{path_id}")
async def delete_path(path_id: str, request: Request):
    """Delete a learning path."""
    user = get_current_user(request)
    deleted = await delete_learning_path(path_id, user["sub"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Path not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Path-topic quizzes — quiz is shown for learning value but does NOT gate
# advancement. Any submission marks the topic complete and unlocks the
# next one. Set this above 0.0 (e.g. 0.8) to re-enable a score gate.
# ---------------------------------------------------------------------------

QUIZ_PASS_THRESHOLD = 0.0


def _strip_answers(questions: list[dict]) -> list[dict]:
    """Strip `correct` and `explain` from a quiz before returning to the
    client at fetch time, so the answer key never leaks pre-submission."""
    return [
        {"q": q["q"], "options": q["options"]}
        for q in questions
    ]


async def _resolve_path_topic(
    path_id: str, index: int, user_id: str,
) -> tuple[dict, dict]:
    """Verify the user owns the path and topic exists. Returns (path, topic)."""
    path = await get_learning_path(path_id, user_id)
    if not path:
        raise HTTPException(status_code=404, detail="Path not found")
    if index < 0 or index >= len(path["topics"]):
        raise HTTPException(status_code=400, detail="Invalid topic index")
    topic_entry = path["topics"][index]
    if not topic_entry.get("session_id"):
        raise HTTPException(
            status_code=400,
            detail="Topic has no videos yet — start the topic first.",
        )
    return path, topic_entry


@app.get("/api/paths/{path_id}/quiz/{index}")
async def get_path_topic_quiz(path_id: str, index: int, request: Request):
    """Return the quiz for a path topic. Lazy-generates + caches per
    session_id, so cross-user shares are free after the first generation."""
    user = get_current_user(request)
    _, topic_entry = await _resolve_path_topic(path_id, index, user["sub"])
    session_id = topic_entry["session_id"]

    questions = await get_quiz(session_id)
    if questions is None:
        ctx = await get_session_topic_and_subtopics(session_id)
        if not ctx:
            raise HTTPException(
                status_code=404, detail="Video session context unavailable.",
            )
        try:
            questions = await generate_quiz(ctx["topic"], ctx["subtopics"])
        except Exception as exc:
            logger.error(
                "Quiz generation failed for session=%s: %s", session_id, exc,
            )
            raise HTTPException(
                status_code=500,
                detail="Could not generate the quiz. Try again in a moment.",
            )
        if not questions:
            raise HTTPException(
                status_code=500,
                detail="Quiz generator returned no valid questions.",
            )
        await save_quiz(session_id, questions)

    return {
        "session_id": session_id,
        "topic": topic_entry["topic"],
        "questions": _strip_answers(questions),
        "pass_threshold": QUIZ_PASS_THRESHOLD,
    }


class QuizSubmitRequest(BaseModel):
    answers: list[int]


@app.post("/api/paths/{path_id}/quiz/{index}/submit")
async def submit_path_topic_quiz(
    path_id: str, index: int, req: QuizSubmitRequest, request: Request,
):
    """Grade a quiz submission server-side. If score >= QUIZ_PASS_THRESHOLD,
    also calls `mark_path_topic_completed` to mark the topic complete and
    unlock the next one. This is the only path to topic completion."""
    user = get_current_user(request)
    _, topic_entry = await _resolve_path_topic(path_id, index, user["sub"])
    session_id = topic_entry["session_id"]

    questions = await get_quiz(session_id)
    if questions is None:
        raise HTTPException(
            status_code=400,
            detail="Fetch the quiz first before submitting.",
        )
    if len(req.answers) != len(questions):
        raise HTTPException(
            status_code=400,
            detail=f"Expected {len(questions)} answers, got {len(req.answers)}.",
        )

    correct_count = 0
    per_question = []
    for q, a in zip(questions, req.answers):
        is_correct = isinstance(a, int) and a == q["correct"]
        if is_correct:
            correct_count += 1
        per_question.append({
            "correct_index": q["correct"],
            "user_index": a,
            "is_correct": is_correct,
            "explain": q.get("explain", ""),
        })

    score = correct_count / len(questions) if questions else 0.0
    passed = score >= QUIZ_PASS_THRESHOLD

    advanced = None
    if passed:
        advanced = await mark_path_topic_completed(path_id, user["sub"], index)
        # Belt-and-braces lookahead: when a topic completes and the next
        # one becomes "current", make sure the topic *after* it has its
        # generation kicked off too. Skips no-op when already running.
        if advanced:
            after = advanced["current_index"] + 1
            topics_now = advanced["topics"]
            if (
                after < len(topics_now)
                and not topics_now[after].get("session_id")
            ):
                asyncio.create_task(_prefetch_next_topic(
                    path_id, user["sub"], after, topics_now[after],
                    is_admin=bool(user.get("is_admin")),
                ))

    return {
        "score": score,
        "correct_count": correct_count,
        "total": len(questions),
        "passed": passed,
        "pass_threshold": QUIZ_PASS_THRESHOLD,
        "per_question": per_question,
        "current_index": advanced["current_index"] if advanced else None,
    }


# ---------------------------------------------------------------------------
# Video generation
# ---------------------------------------------------------------------------


@app.post("/api/generate")
async def generate_video(req: TopicRequest, request: Request):
    """Start video generation or return cached result. Sign-in required."""
    user = get_current_user(request)
    is_admin = bool(user.get("is_admin"))
    user_id = user["sub"]

    normalized = await normalize_topic(req.topic)
    embedding = await generate_embedding(normalized)

    cached = await check_semantic_cache(embedding)
    if cached:
        h_id = generate_id()
        await add_search_history(
            h_id, user_id, req.topic, cached.get("id"), status="completed",
        )
        return {
            "status": "cached",
            "videos": cached["videos"],
            "topic": cached["topic"],
            "session_id": cached.get("id"),
            "final_video_url": cached.get("final_video_url"),
            # Hooks are admin-only — strip cached hook URLs from non-admin
            # responses so an admin's previously-cached hook can't leak via
            # a topic-name collision.
            "hook_video_url": cached.get("hook_video_url") if is_admin else None,
        }

    # Prevent duplicate in-flight generations for the same topic.
    in_flight = await find_active_session_by_topic(req.topic)
    if in_flight:
        await add_search_history(
            generate_id(), user_id, req.topic, in_flight, status="processing",
        )
        return {"status": "processing", "session_id": in_flight}

    # Lifetime quota gate — atomic count+insert under a per-user row
    # lock so two parallel submissions can't both pass at count=N. Admins
    # skip the lock since they're unlimited.
    if not is_admin:
        video_id = await claim_video_slot(
            user_id, EDUCATIONAL_QUOTA, req.topic, embedding,
        )
        if video_id is None:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"You've used your {EDUCATIONAL_QUOTA} free educational "
                    "videos. Cached topics still work — join the waitlist "
                    "for full access."
                ),
            )
    else:
        video_id = await create_session(
            req.topic, embedding, created_by_user_id=user_id,
        )
    await add_search_history(
        generate_id(), user_id, req.topic, video_id, status="processing",
    )
    asyncio.create_task(
        run_pipeline(video_id, req.topic, user_id=user_id, is_admin=is_admin),
    )
    return {"status": "processing", "session_id": video_id}


# ---------------------------------------------------------------------------
# System-design videos — fixed 5-section pedagogy (problem → architecture →
# possible_solutions → best_solution → tradeoffs), all 5 sections rendered in
# parallel via Cloud Tasks then stitched by the renderer's /compose endpoint.
# ---------------------------------------------------------------------------


@app.post("/api/system-design")
async def generate_system_design(req: TopicRequest, request: Request):
    """Start a system-design video or return cached result.

    Cache lookup uses **exact-text matching only** — no semantic similarity.
    The proper noun IS the request here: "Design Twitter" and "Design
    WhatsApp" are distinct system designs that text-embedding-004 happens
    to cluster tightly because they share the "popular tech product" basin
    in embedding space. Even at threshold 0.95+ the false-positive rate is
    too high to be useful, so we don't try.

    Distinct topic strings → always distinct generations.
    Same topic string (case-insensitive) → cache hit.

    Lookup order:
      1. Exact-text completed-parent match → return cached.
      2. Exact-text in-flight session → return its session_id (dedup
         simultaneous duplicate submissions).
      3. Fresh generation.
    """
    topic = req.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="topic is required")

    # System-design is admin-only — heavier pipeline (5 parallel chapters,
    # outline + dossier + thumbnail) than /api/generate, kept off the
    # public surface for cost control until we open it up.
    user = get_current_user(request)
    require_admin(user)

    # L0: exact case-insensitive text match against completed parents.
    # No LLM / embedding cost.
    exact_hit = await find_completed_parent_by_topic(
        topic, video_type="system_design",
    )
    if exact_hit:
        if user:
            h_id = generate_id()
            await add_search_history(
                h_id, user["sub"], topic, exact_hit.get("id"), status="completed",
            )
        return {
            "status": "cached",
            "videos": exact_hit["videos"],
            "topic": exact_hit["topic"],
            "final_video_url": exact_hit.get("final_video_url"),
            "hook_video_url": exact_hit.get("hook_video_url"),
            "session_id": exact_hit.get("id"),
        }

    # L1: in-flight dedup (also exact-text, also video_type-filtered).
    in_flight = await find_active_session_by_topic(topic, video_type="system_design")
    if in_flight:
        if user:
            await add_search_history(
                generate_id(), user["sub"], topic, in_flight, status="processing",
            )
        return {"status": "processing", "session_id": in_flight}

    # L2: fresh generation. We still compute an embedding so the row is
    # consistent with the schema (and so future cross-mode isolation
    # queries see a populated vector), but we never *look up* by it.
    embedding = await generate_embedding(topic)
    video_id = await create_session(topic, embedding, video_type="system_design")
    user_id = user["sub"] if user else None
    if user_id:
        await add_search_history(
            generate_id(), user_id, topic, video_id, status="processing",
        )
    asyncio.create_task(run_system_design_pipeline(video_id, topic, user_id=user_id))
    return {"status": "processing", "session_id": video_id}


async def run_system_design_pipeline(
    video_id: str, topic: str, user_id: str | None = None,
) -> None:
    """Outline the 5 sections, then enqueue all 5 in parallel via Cloud Tasks.

    Returns as soon as enqueue finishes; per-section progress, finalization,
    and the stitched-video compose call are all driven by the agents service.
    """
    try:
        await update_session_stage(
            video_id, "researching", "Researching topic specifics...",
        )

        # Step 1: dossier — one Gemini call producing core_components,
        # anti_generic_anchors, visual_signature, etc. Grounds the outline,
        # YouTube metadata, and Imagen prompt downstream so chapters/title/
        # thumbnail all reference real components for THIS topic.
        try:
            dossier = await generate_topic_dossier(topic)
        except Exception as exc:
            # Dossier is best-effort: a failure here shouldn't kill the
            # video. Fall through with None and the outline reverts to its
            # un-grounded behavior.
            logger.warning(
                "Topic dossier failed for %r (continuing without): %s",
                topic, exc,
            )
            dossier = None

        if dossier is not None:
            await set_parent_dossier(video_id, dossier)

        await update_session_stage(
            video_id, "researching", "Outlining system design sections...",
        )

        try:
            outline = await generate_system_design_outline(topic, dossier=dossier)
        except Exception as exc:
            logger.exception("System-design outline failed for %r: %s", topic, exc)
            await mark_failed(video_id, f"Outline generation failed: {exc}")
            return

        sections = outline.get("sections") or []
        if len(sections) != len(SYSTEM_DESIGN_SECTION_KINDS):
            await mark_failed(
                video_id,
                f"Expected {len(SYSTEM_DESIGN_SECTION_KINDS)} sections, "
                f"got {len(sections)}",
            )
            return

        # Persist the outline so /retry can rebuild subtopic_data later
        # without re-calling generate_system_design_outline (which would
        # produce a slightly different narrative_arc and break cohesion
        # with the already-rendered sibling chapters).
        await set_parent_outline(video_id, outline)

        # Insert all 5 child rows up-front so the WebSocket sees the full
        # ordered list immediately. Order in the final stitched video is
        # determined by subtopic_index (problem=0 ... tradeoffs=4) regardless
        # of which section finishes rendering first.
        for i, sec in enumerate(sections):
            await create_subtopic_record(
                parent_id=video_id,
                subtopic_title=sec["title"],
                subtopic_index=i,
                section_kind=sec["kind"],
            )

        await update_session_stage(
            video_id, "generating", "Generating section videos in parallel...",
        )

        # Build a compact "outline_summary" carrying the titles + briefs of
        # ALL chapters. Each section gets a copy so its scriptwriter knows
        # what came before and what comes next, and can write transitions
        # instead of standalone clips with their own intros/outros.
        outline_summary = [
            {
                "kind": s["kind"],
                "title": s["title"],
                "content_brief": s["content_brief"],
                "key_concepts": s.get("key_concepts", []),
                "target_minutes": s["target_minutes"],
            }
            for s in sections
        ]

        narrative_arc = outline.get("narrative_arc", "")
        total_sections = len(sections)

        # Enqueue the opening hook in parallel with the 5 chapter tasks. We
        # pass the chapter titles + narrative arc as the "curriculum" so the
        # hook_writer can reference the actual journey the viewer is about
        # to take. Best-effort: hook failures never fail the parent video.
        await enqueue_hook_task(
            video_id=video_id, topic=topic, mode="system_design",
            curriculum_summary=json.dumps({
                "narrative_arc": narrative_arc,
                "sections": [
                    {"title": s["title"], "kind": s["kind"]}
                    for s in sections
                ],
            }),
        )

        # Fan out — Cloud Tasks dispatches all 5 concurrently. Each task
        # receives the FULL outline so the cohesive-narrative prompts in
        # scriptwriter_section can reason about position and transitions.
        for i, sec in enumerate(sections):
            await enqueue_subtopic_task(
                video_id=video_id,
                subtopic_data={
                    "subtopic_title": sec["title"],
                    "section_kind": sec["kind"],
                    "content_brief": sec["content_brief"],
                    "key_concepts": sec.get("key_concepts", []),
                    "diagram_intent": sec.get("diagram_intent"),
                    "target_minutes": sec["target_minutes"],
                    "transition_in": sec.get("transition_in"),
                    "transition_out": sec.get("transition_out"),
                    "position": i,
                    "total_sections": total_sections,
                    "is_first": i == 0,
                    "is_last": i == total_sections - 1,
                    "narrative_arc": narrative_arc,
                    "outline_summary": outline_summary,
                    "mode": "system_design",
                    "user_id": user_id,
                    "topic": topic,
                },
                index=i,
            )
    except Exception as exc:
        logger.exception(
            "run_system_design_pipeline failed for video_id=%s: %s", video_id, exc,
        )
        await mark_failed(video_id, str(exc))


# ---------------------------------------------------------------------------
# /api/generate-shorts — single 50-58s vertical (9:16) Manim video for
# YouTube Shorts / Reels / TikTok. Exact-text cache discipline (paraphrases
# regenerate, giving variety on the same topic), and skips outline +
# fan-out — there's exactly one child video and nothing to stitch.
# `finalize_if_all_done` promotes that child's URL to the parent's
# `final_video_url` so the existing YouTube publish flow works unchanged.
# Admin-only (see require_admin call in the handler).
# ---------------------------------------------------------------------------


@app.post("/api/generate-shorts")
async def generate_shorts(req: ShortsTopicRequest, request: Request):
    """Start a vertical Manim Short for the given topic, or return a cached one."""
    topic = req.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="topic is required")

    user = get_current_user(request)
    require_admin(user)

    exact_hit = await find_completed_parent_by_topic(topic, video_type="shorts")
    if exact_hit:
        if user:
            await add_search_history(
                generate_id(), user["sub"], topic, exact_hit.get("id"),
                status="completed",
            )
        return {
            "status": "cached",
            "videos": exact_hit["videos"],
            "topic": exact_hit["topic"],
            "final_video_url": exact_hit.get("final_video_url"),
            "hook_video_url": exact_hit.get("hook_video_url"),
            "session_id": exact_hit.get("id"),
        }

    in_flight = await find_active_session_by_topic(topic, video_type="shorts")
    if in_flight:
        if user:
            await add_search_history(
                generate_id(), user["sub"], topic, in_flight, status="processing",
            )
        return {"status": "processing", "session_id": in_flight}

    embedding = await generate_embedding(topic)
    video_id = await create_session(topic, embedding, video_type="shorts")
    user_id = user["sub"] if user else None
    if user_id:
        await add_search_history(
            generate_id(), user_id, topic, video_id, status="processing",
        )
    asyncio.create_task(run_shorts_pipeline(video_id, topic, user_id=user_id))
    return {"status": "processing", "session_id": video_id}


async def run_shorts_pipeline(
    video_id: str, topic: str, user_id: str | None = None,
) -> None:
    """Insert one child row at index 0 and enqueue a single shorts task.

    No outline phase, no fan-out — the agents service's shorts_pipeline
    picks the surprising fact, scripts, generates Manim, narrates, and
    renders end-to-end. On completion `finalize_if_all_done` promotes the
    single child's video_url to the parent's final_video_url, so the
    YouTube publish flow has something to upload without a compile step.
    """
    try:
        await update_session_stage(
            video_id, "scripting", "Picking the surprising fact...",
        )
        await create_subtopic_record(
            parent_id=video_id, subtopic_title=topic, subtopic_index=0,
        )

        # Enqueue the 9:16 vertical hook in parallel with the shorts task.
        # Best-effort: hook failures never fail the parent video.
        await enqueue_hook_task(
            video_id=video_id, topic=topic, mode="shorts",
            curriculum_summary=None,
        )

        await enqueue_subtopic_task(
            video_id=video_id,
            subtopic_data={
                "subtopic_title": topic,
                "topic": topic,
                "session_id": video_id,
                "mode": "shorts",
                "user_id": user_id,
            },
            index=0,
        )
    except Exception as exc:
        logger.exception(
            "run_shorts_pipeline failed for video_id=%s: %s", video_id, exc,
        )
        await mark_failed(video_id, str(exc))



# ---------------------------------------------------------------------------
# Chapter revision — apply user feedback to a previously-rendered chapter.
# ---------------------------------------------------------------------------


class ReviseChapterRequest(BaseModel):
    feedback: str


@app.post("/api/system-design/{parent_id}/chapters/{index}/revise")
async def revise_chapter(
    parent_id: str, index: int, req: ReviseChapterRequest, request: Request,
):
    """Re-render one chapter of a system-design video from user feedback.

    The chapter must have completed at least once (so its manim_code +
    audio_script are persisted). The agents service runs an editor pass
    on the existing code, re-narrates, re-renders, and the parent is
    re-stitched via /compose.

    The same WebSocket (`/ws/status/{parent_id}`) reflects the revised
    chapter's stage transitions: `editing → coding → narrating →
    rendering → completed`, with the parent flipping back to `stitching`
    while compose runs.
    """
    user = get_current_user(request)
    require_admin(user)
    user_id = user["sub"]
    feedback = req.feedback.strip()
    if not feedback:
        raise HTTPException(status_code=400, detail="feedback is required")
    if len(feedback) > 4000:
        raise HTTPException(status_code=400, detail="feedback too long (max 4000 chars)")

    chapter = await get_chapter_artifacts(parent_id, index)
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    if not chapter.get("manim_code"):
        raise HTTPException(
            status_code=409,
            detail=(
                "Chapter has no stored render code yet — revisions are only "
                "available after the original render completes."
            ),
        )

    logger.info(
        "[revise] parent_id=%s index=%d feedback=%r",
        parent_id, index, feedback[:80],
    )

    # Carry user_id + topic forward so the agents-side history-write logic
    # has the same context it had during the original generation.
    subtopic_data = {
        "user_id": user_id,
        "topic": "",  # the agent doesn't need the parent topic for revisions
        "subtopic_title": chapter["subtopic_title"],
        "section_kind": chapter["section_kind"],
    }

    await enqueue_revision_task(
        parent_id=parent_id,
        index=index,
        feedback=feedback,
        subtopic_data=subtopic_data,
    )

    return {
        "status": "processing",
        "session_id": parent_id,
        "index": index,
        "revision": chapter["revision"],
    }


# ---------------------------------------------------------------------------
# Chapter retry — re-run the section pipeline for a chapter that failed.
# ---------------------------------------------------------------------------


@app.post("/api/system-design/{parent_id}/chapters/{index}/retry")
async def retry_chapter(parent_id: str, index: int, request: Request):
    """Re-enqueue a failed system-design chapter from scratch.

    Distinct from /revise: revisions need stored manim_code (a previously
    successful render) and run the editor pipeline. Retries are for chapters
    that *never* produced a video, so we re-run the same scriptwriter →
    manim_generator → render+fix pipeline the original generation used,
    rebuilding the section's subtopic_data from the parent's persisted
    outline so narrative_arc / outline_summary stay byte-identical to the
    other chapters.
    """
    user = get_current_user(request)
    require_admin(user)
    user_id = user["sub"]
    chapter = await get_chapter_artifacts(parent_id, index)
    if chapter is None:
        raise HTTPException(status_code=404, detail="Chapter not found")
    if chapter.get("status") != "failed":
        raise HTTPException(
            status_code=409,
            detail="Chapter is not in a failed state — only failed chapters can be retried.",
        )

    outline = await get_parent_outline(parent_id)
    if outline is None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Cannot retry: this video pre-dates outline persistence. "
                "Please regenerate the topic from scratch."
            ),
        )

    sections = outline.get("sections") or []
    if index < 0 or index >= len(sections):
        raise HTTPException(
            status_code=400,
            detail=f"Chapter index {index} out of range for stored outline.",
        )

    sec = sections[index]
    narrative_arc = outline.get("narrative_arc", "")
    total_sections = len(sections)
    outline_summary = [
        {
            "kind": s["kind"],
            "title": s["title"],
            "content_brief": s["content_brief"],
            "key_concepts": s.get("key_concepts", []),
            "target_minutes": s["target_minutes"],
        }
        for s in sections
    ]

    parent_topic = (await get_parent_topic(parent_id)) or ""

    logger.info(
        "[retry] parent_id=%s index=%d title=%r",
        parent_id, index, sec.get("title"),
    )

    await reset_subtopic_for_retry(parent_id, index)
    await reopen_parent_for_retry(parent_id)

    await enqueue_subtopic_task(
        video_id=parent_id,
        subtopic_data={
            "subtopic_title": sec["title"],
            "section_kind": sec["kind"],
            "content_brief": sec["content_brief"],
            "key_concepts": sec.get("key_concepts", []),
            "diagram_intent": sec.get("diagram_intent"),
            "target_minutes": sec["target_minutes"],
            "transition_in": sec.get("transition_in"),
            "transition_out": sec.get("transition_out"),
            "position": index,
            "total_sections": total_sections,
            "is_first": index == 0,
            "is_last": index == total_sections - 1,
            "narrative_arc": narrative_arc,
            "outline_summary": outline_summary,
            "mode": "system_design",
            "user_id": user_id,
            "topic": parent_topic,
        },
        index=index,
    )

    return {
        "status": "processing",
        "session_id": parent_id,
        "index": index,
    }


# ---------------------------------------------------------------------------
# User-driven compose — home-page users pick which subtopic videos they like
# and stitch them into a single MP4 via the renderer's /compose endpoint.
# (System-design auto-stitches in agents/db.py:finalize_if_all_done; the
# home-page modes don't, so this endpoint is the only way they get a
# final_video_url.)
# ---------------------------------------------------------------------------


RENDER_SERVICE_URL = os.getenv("RENDER_SERVICE_URL", "")


class ComposeSelectionRequest(BaseModel):
    selected_indices: list[int]
    include_hook: bool = True


def _synthesize_outline_from_children(
    topic: str,
    children: list[dict],
    section_durations: list[float] | None = None,
) -> dict:
    """Minimal outline shape for lecture-mode parents that didn't persist
    one. Matches what generate_youtube_metadata reads: title, narrative_arc,
    sections[].{title,kind,key_concepts,target_minutes,actual_seconds}.

    `section_durations` (when supplied, ordered the same as `children`)
    populates `actual_seconds` so the YouTube chapter timestamps reflect
    what's actually in the stitched MP4 instead of the 2-minute default.
    """
    sections = []
    for i, c in enumerate(children):
        section = {
            "title": c["subtopic_title"],
            "kind": "lecture",
            "key_concepts": [],
            "target_minutes": 2.0,
        }
        if section_durations and i < len(section_durations) and section_durations[i] > 0:
            section["actual_seconds"] = float(section_durations[i])
        sections.append(section)
    return {
        "title": topic,
        "narrative_arc": f"A walkthrough of {topic} in {len(children)} parts.",
        "sections": sections,
    }


@app.post("/api/sessions/{parent_id}/compose")
async def compose_selected_videos(parent_id: str, req: ComposeSelectionRequest):
    """Stitch a user-selected subset of a session's subtopic videos into one
    MP4. Used by the home page so a user can compile their favourite videos
    before publishing to YouTube.

    Always sorts the selected indices ascending by subtopic_index — the
    client's selection order is ignored (original generation order only).
    Persists `final_video_url` and synthesizes a minimal outline for
    lecture-mode parents (story/explainer pipelines already persist one).
    """
    if not RENDER_SERVICE_URL:
        raise HTTPException(
            status_code=503, detail="Renderer service is not configured.",
        )

    indices = sorted(set(int(i) for i in req.selected_indices))
    if len(indices) < 2:
        raise HTTPException(
            status_code=400,
            detail="Select at least 2 videos to compile.",
        )

    state = await get_youtube_state(parent_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if state.get("youtube_status") in ("pending", "uploading"):
        raise HTTPException(
            status_code=409,
            detail=(
                "A YouTube publish is in flight — wait for it to finish "
                "before re-stitching."
            ),
        )

    children = await get_ordered_child_video_urls(parent_id)
    if not children:
        raise HTTPException(
            status_code=409,
            detail="No completed subtopic videos to stitch.",
        )

    by_index = {c["subtopic_index"]: c for c in children}
    missing = [i for i in indices if i not in by_index]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Indices not completed: {missing}",
        )

    selected = [by_index[i] for i in indices]
    section_video_urls = [
        {
            "subtopic_index": c["subtopic_index"],
            "section_kind": c.get("section_kind"),
            "video_url": c["video_url"],
        }
        for c in selected
    ]

    # Prepend the YouTube hook (if it rendered successfully AND the user
    # opted in) so the published video opens with the Problem-Agitator-
    # Solution intro. Index -1 sorts before any subtopic_index ≥ 0 if the
    # renderer ever re-sorts; the renderer's _ffmpeg_concat respects the
    # order in the list as-is, so this is just defensive labeling.
    hook_url = state.get("hook_video_url") if req.include_hook else None
    if hook_url:
        section_video_urls.insert(0, {
            "subtopic_index": -1,
            "section_kind": "hook",
            "video_url": hook_url,
        })

    headers = {"Content-Type": "application/json"}
    if "run.app" in RENDER_SERVICE_URL:
        headers["Authorization"] = f"Bearer {_get_auth_token(RENDER_SERVICE_URL)}"

    logger.info(
        "[compose] user-driven parent_id=%s stitching %d of %d sections "
        "(hook=%s, include_hook=%s)",
        parent_id, len(selected), len(children),
        "yes" if hook_url else "no", req.include_hook,
    )
    try:
        async with httpx.AsyncClient(timeout=300, headers=headers) as client:
            resp = await client.post(
                f"{RENDER_SERVICE_URL}/compose",
                json={
                    "session_id": parent_id,
                    "section_video_urls": section_video_urls,
                },
            )
            resp.raise_for_status()
            body = resp.json()
    except httpx.HTTPError as exc:
        logger.exception("[compose] renderer call failed parent_id=%s", parent_id)
        raise HTTPException(status_code=502, detail=f"Renderer failed: {exc}")

    final_url = body.get("final_video_url")
    if not final_url:
        raise HTTPException(
            status_code=502, detail="Renderer returned no final_video_url",
        )

    await set_final_video_url(parent_id, final_url)

    # Lecture-mode parents don't persist an outline at generation time.
    # Synthesize one from the *selected* subtopics so the YouTube chapter
    # list and tags reflect what's actually in the stitched MP4. The
    # renderer reports the per-section durations it just measured via
    # ffprobe — feed them into the outline so chapter timestamps are
    # second-accurate instead of using the 2-minute default.
    section_durations = [float(d) for d in (body.get("section_durations") or [])]
    if not await has_outline(parent_id):
        topic = (await get_parent_topic(parent_id)) or "Educational video"
        await set_parent_outline(
            parent_id,
            _synthesize_outline_from_children(topic, selected, section_durations),
        )

    return {
        "status": "success",
        "session_id": parent_id,
        "final_video_url": final_url,
        "stitched_count": len(selected),
    }


# ---------------------------------------------------------------------------
# YouTube publishing — preview generated assets on /system-design/[id], then
# either click the one-click "Publish" button (uploads to a single
# platform-owned channel) or copy/download the assets and upload manually.
# ---------------------------------------------------------------------------

GCS_BUCKET = os.getenv("GCS_BUCKET", "")


def _upload_thumbnail_to_gcs(parent_id: str, png_bytes: bytes) -> str:
    """Upload a thumbnail PNG to the same GCS bucket the renderer uses for
    MP4s. Returns the public URL. Synchronous — caller wraps in to_thread."""
    if not GCS_BUCKET:
        raise RuntimeError("GCS_BUCKET env var is not set")
    from google.cloud import storage

    client = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT"))
    bucket = client.bucket(GCS_BUCKET)
    blob = bucket.blob(f"youtube-thumbnails/{parent_id}.png")
    blob.upload_from_string(png_bytes, content_type="image/png")
    blob.make_public()
    return blob.public_url


async def _generate_and_persist_youtube_assets(
    parent_id: str, outline: dict, dossier: dict | None = None,
) -> dict:
    """Run Gemini metadata for the outline + dossier, persist it, and
    return the assets payload the frontend renders. Used by both the
    prepare endpoint and the publish task (when the user skipped prepare).

    Thumbnail generation (Imagen 3 + GCS upload) is intentionally disabled
    so previews/publishes don't burn image-gen quota. YouTube auto-picks a
    keyframe from the uploaded MP4 if no thumbnail is supplied.
    """
    if dossier is None:
        dossier = await get_parent_dossier(parent_id)
    metadata = await youtube_metadata.generate_youtube_metadata(
        outline, dossier=dossier,
    )
    # --- thumbnail generation disabled ---
    # image_prompt = (
    #     metadata.get("image_prompt")
    #     or youtube_metadata._fallback_image_prompt(outline, dossier=dossier)
    # )
    # thumb_bytes = await youtube_metadata.generate_thumbnail_image(image_prompt)
    # thumbnail_url = await asyncio.to_thread(
    #     _upload_thumbnail_to_gcs, parent_id, thumb_bytes,
    # )
    thumbnail_url = None
    await set_youtube_assets(parent_id, metadata, thumbnail_url)
    logger.info(
        "[youtube] assets prepared parent_id=%s tags=%d hashtags=%d",
        parent_id,
        len(metadata.get("tags", [])), len(metadata.get("hashtags", [])),
    )
    return {**metadata, "thumbnail_url": thumbnail_url}


async def _generate_and_persist_shorts_youtube_assets(
    parent_id: str, topic: str,
) -> dict:
    """Shorts variant of `_generate_and_persist_youtube_assets`.

    Skips outline/dossier — Shorts metadata is keyed off the topic alone
    (one surprising fact, no chapter list, no key-concepts column). Also
    skips thumbnail generation: YouTube uses the first frame of a Short
    as the shelf thumbnail, and a custom Imagen render is largely ignored
    on the Shorts shelf — saves a per-publish Imagen call.
    """
    metadata = await youtube_metadata.generate_shorts_youtube_metadata(topic)
    thumbnail_url = None
    await set_youtube_assets(parent_id, metadata, thumbnail_url)
    logger.info(
        "[youtube] shorts assets prepared parent_id=%s tags=%d hashtags=%d",
        parent_id,
        len(metadata.get("tags", [])), len(metadata.get("hashtags", [])),
    )
    return {**metadata, "thumbnail_url": thumbnail_url}


def _assets_response(parent_id: str, state: dict) -> dict:
    """Shape the response for /youtube-assets and /publish-youtube success."""
    metadata = state.get("youtube_metadata") or {}
    return {
        "session_id": parent_id,
        "topic": state.get("topic"),
        "final_video_url": state.get("final_video_url"),
        "thumbnail_url": state.get("youtube_thumbnail_url"),
        "title": metadata.get("title"),
        "description": metadata.get("description"),
        "tags": metadata.get("tags") or [],
        "chapters": metadata.get("chapters") or [],
        "status": state.get("youtube_status"),
        "youtube_url": state.get("youtube_url"),
        "youtube_video_id": state.get("youtube_video_id"),
        "error": state.get("youtube_error"),
        "published_at": (
            state["youtube_published_at"].isoformat()
            if state.get("youtube_published_at") else None
        ),
    }


@app.post("/api/sessions/{parent_id}/prepare-youtube")
@app.post("/api/system-design/{parent_id}/prepare-youtube")
async def prepare_youtube_assets(parent_id: str, request: Request, regenerate: bool = False):
    """Generate (or return cached) YouTube title, description, tags, and
    thumbnail PNG for a finished system-design video. Synchronous — Imagen
    + Gemini together take ~10-25 seconds.

    Pass `?regenerate=true` to force fresh metadata + thumbnail (overwrites
    the previously persisted assets). Without it, calling twice is cheap —
    the second call returns the cached payload instantly.

    The returned assets are also persisted, so the publish-task handler
    re-uses them (no double LLM bill if the user previews then publishes)."""
    require_admin(get_current_user(request))
    state = await get_youtube_state(parent_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Video not found")
    if not state.get("final_video_url"):
        raise HTTPException(
            status_code=409,
            detail="Video is not finished yet — render it first.",
        )
    if state.get("youtube_status") in ("pending", "uploading"):
        raise HTTPException(
            status_code=409,
            detail="A publish is already in flight; wait for it to finish before regenerating.",
        )

    have_metadata = bool(state.get("youtube_metadata"))
    if have_metadata and not regenerate:
        return _assets_response(parent_id, state)

    video_type = await get_parent_video_type(parent_id) or "lecture"

    try:
        if video_type == "shorts":
            # Shorts skip outline lookup — there's no multi-section
            # structure, just a topic and a single 60s vertical video.
            topic = (state.get("topic") or "").strip()
            if not topic:
                topic = (await get_parent_topic(parent_id)) or "Educational short"
            await _generate_and_persist_shorts_youtube_assets(parent_id, topic)
        else:
            outline = await get_parent_outline(parent_id)
            if outline is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "No persisted outline — this video pre-dates outline "
                        "persistence. Regenerate the topic from scratch."
                    ),
                )
            await _generate_and_persist_youtube_assets(parent_id, outline)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("[youtube] prepare failed parent_id=%s: %s", parent_id, exc)
        raise HTTPException(status_code=500, detail=f"Asset generation failed: {exc}")

    fresh = await get_youtube_state(parent_id)
    return _assets_response(parent_id, fresh or state)


@app.get("/api/sessions/{parent_id}/youtube-assets")
@app.get("/api/system-design/{parent_id}/youtube-assets")
async def get_youtube_assets(parent_id: str, request: Request):
    """Page-load fetch. Returns the persisted YouTube assets (or 404 if
    they haven't been prepared yet — the UI shows a 'Prepare' button)."""
    require_admin(get_current_user(request))
    state = await get_youtube_state(parent_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Video not found")
    return _assets_response(parent_id, state)


@app.post("/api/sessions/{parent_id}/publish-youtube")
@app.post("/api/system-design/{parent_id}/publish-youtube")
async def publish_to_youtube(parent_id: str, request: Request):
    """Trigger a YouTube upload for a finished system-design video.

    Idempotent: if youtube_status is already 'pending'/'uploading'/'published'
    the call no-ops and returns the current state. Failed publishes can be
    retried by the same call.

    If the user clicked publish without preparing first, the publish-task
    handler will lazily generate the assets — no extra round-trip needed.
    """
    require_admin(get_current_user(request))
    if not youtube_publisher.is_configured():
        raise HTTPException(
            status_code=503,
            detail=(
                "YouTube publishing is not configured on this server "
                "(missing YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / "
                "YOUTUBE_REFRESH_TOKEN env vars)."
            ),
        )

    state = await get_youtube_state(parent_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Video not found")
    if not state.get("final_video_url"):
        raise HTTPException(
            status_code=409,
            detail="Video is not finished yet — no stitched MP4 to publish.",
        )

    if state.get("youtube_status") in ("pending", "uploading"):
        return {
            "status": state["youtube_status"],
            "session_id": parent_id,
        }
    if state.get("youtube_status") == "published":
        return {
            "status": "published",
            "session_id": parent_id,
            "youtube_url": state.get("youtube_url"),
            "youtube_video_id": state.get("youtube_video_id"),
        }

    claimed = await claim_youtube_publish_slot(parent_id)
    if not claimed:
        # Lost the race — re-read and return whatever the winner set.
        fresh = await get_youtube_state(parent_id)
        return {
            "status": (fresh or {}).get("youtube_status") or "unknown",
            "session_id": parent_id,
        }

    await enqueue_youtube_publish_task(parent_id)

    logger.info("[youtube] publish enqueued parent_id=%s", parent_id)
    return {"status": "pending", "session_id": parent_id}


@app.get("/api/sessions/{parent_id}/youtube-status")
@app.get("/api/system-design/{parent_id}/youtube-status")
async def get_youtube_publish_status(parent_id: str, request: Request):
    """Lightweight polling endpoint for the publish-button spinner. Returns
    just the publish state — for the full asset payload use /youtube-assets."""
    require_admin(get_current_user(request))
    state = await get_youtube_state(parent_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Video not found")
    return {
        "session_id": parent_id,
        "status": state.get("youtube_status"),
        "youtube_url": state.get("youtube_url"),
        "youtube_video_id": state.get("youtube_video_id"),
        "youtube_thumbnail_url": state.get("youtube_thumbnail_url"),
        "error": state.get("youtube_error"),
        "published_at": (
            state["youtube_published_at"].isoformat()
            if state.get("youtube_published_at") else None
        ),
    }


class YoutubePublishTaskRequest(BaseModel):
    parent_id: str


@app.post("/youtube/publish-task")
async def youtube_publish_task(req: YoutubePublishTaskRequest):
    """Cloud Tasks handler — does the actual upload.

    Reuses persisted metadata + GCS thumbnail when /prepare-youtube was
    called first. If the user skipped prepare, lazily generates both before
    upload (so a one-click publish still works).

    Cloud Run validates the OIDC bearer token at the platform level when
    the queue is configured with `oidc_token`. We don't re-verify it here
    (matches the existing /process-subtopic-task pattern in agents/main.py).
    """
    parent_id = req.parent_id
    logger.info("[youtube] publish-task start parent_id=%s", parent_id)

    claimed = await claim_youtube_uploading(parent_id)
    if not claimed:
        # Either already published, already uploading, or never queued —
        # 200 so Cloud Tasks doesn't retry.
        logger.info(
            "[youtube] publish-task skipped (slot not claimed) parent_id=%s",
            parent_id,
        )
        return {"status": "skipped"}

    import tempfile

    state = await get_youtube_state(parent_id)
    if state is None or not state.get("final_video_url"):
        await mark_youtube_failed(parent_id, "Video or final_video_url missing")
        raise HTTPException(status_code=404, detail="Video not found")

    video_tmp: str | None = None
    try:
        # Reuse persisted assets if /prepare-youtube ran. Otherwise generate
        # them now so a no-prepare publish still produces the same artifacts.
        # Thumbnail generation is currently disabled — YouTube picks a keyframe.
        metadata = state.get("youtube_metadata")
        if not metadata:
            video_type = await get_parent_video_type(parent_id) or "lecture"
            if video_type == "shorts":
                topic = (state.get("topic") or "").strip()
                if not topic:
                    topic = (await get_parent_topic(parent_id)) or "Educational short"
                generated = await _generate_and_persist_shorts_youtube_assets(
                    parent_id, topic,
                )
            else:
                outline = await get_parent_outline(parent_id)
                if outline is None:
                    await mark_youtube_failed(
                        parent_id, "No persisted outline for this video",
                    )
                    return {"status": "failed", "error": "no_outline"}
                generated = await _generate_and_persist_youtube_assets(
                    parent_id, outline,
                )
            metadata = {
                "title": generated["title"],
                "description": generated["description"],
                "tags": generated["tags"],
                "chapters": generated.get("chapters", []),
            }

        # If the parent has a YouTube hook, stitch [hook + final_video_url]
        # into a fresh MP4 first and upload THAT. Keeps the in-app
        # final_video_url untouched (chapters-only) so the in-app HookPlayer
        # doesn't replay the hook a second time after the chapters card.
        # Falls back silently to the original final_video_url if the
        # renderer call fails — the publish should not block on a hook.
        #
        # GUARD: only prepend for modes whose final_video_url is auto-built
        # (system_design auto-compose; shorts single-child promotion).
        # Lecture mode goes through /api/sessions/{id}/compose first, which
        # ALREADY prepends the hook — re-prepending here would publish the
        # hook twice back-to-back.
        upload_url = state["final_video_url"]
        hook_url = state.get("hook_video_url")
        publish_video_type = await get_parent_video_type(parent_id) or "lecture"
        should_prepend_hook = (
            hook_url
            and RENDER_SERVICE_URL
            and publish_video_type in ("system_design", "shorts")
        )
        if should_prepend_hook:
            try:
                stitch_headers = {"Content-Type": "application/json"}
                if "run.app" in RENDER_SERVICE_URL:
                    stitch_headers["Authorization"] = (
                        f"Bearer {_get_auth_token(RENDER_SERVICE_URL)}"
                    )
                async with httpx.AsyncClient(
                    timeout=300, headers=stitch_headers,
                ) as client:
                    resp = await client.post(
                        f"{RENDER_SERVICE_URL}/compose",
                        json={
                            "session_id": f"{parent_id}_youtube",
                            "section_video_urls": [
                                {
                                    "subtopic_index": -1,
                                    "section_kind": "hook",
                                    "video_url": hook_url,
                                },
                                {
                                    "subtopic_index": 0,
                                    "section_kind": None,
                                    "video_url": state["final_video_url"],
                                },
                            ],
                        },
                    )
                    resp.raise_for_status()
                    body = resp.json()
                    stitched = body.get("final_video_url")
                    if stitched:
                        upload_url = stitched
                        logger.info(
                            "[youtube] hook prepended for upload parent_id=%s",
                            parent_id,
                        )
            except Exception as exc:
                logger.warning(
                    "[youtube] hook prepend failed parent_id=%s — "
                    "uploading without hook: %s",
                    parent_id, exc,
                )

        # Stream the MP4 from GCS to a local file (resumable upload needs a path).
        video_fd, video_tmp = tempfile.mkstemp(suffix=".mp4")
        os.close(video_fd)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=30, read=600, write=30, pool=60),
        ) as client:
            async with client.stream("GET", upload_url) as r:
                r.raise_for_status()
                with open(video_tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(8 * 1024 * 1024):
                        f.write(chunk)
        logger.info(
            "[youtube] mp4 staged parent_id=%s bytes=%d",
            parent_id, os.path.getsize(video_tmp),
        )

        result = await youtube_publisher.upload_video(
            video_tmp,
            title=metadata["title"],
            description=metadata["description"],
            tags=metadata.get("tags") or [],
            thumbnail_path=None,
        )

        await mark_youtube_published(
            parent_id,
            youtube_video_id=result.video_id,
            youtube_url=result.url,
            metadata=metadata,
        )
        logger.info(
            "[youtube] publish-task done parent_id=%s video_id=%s",
            parent_id, result.video_id,
        )
        return {"status": "published", "youtube_url": result.url}
    except Exception as exc:
        logger.exception(
            "[youtube] publish-task failed parent_id=%s: %s", parent_id, exc,
        )
        await mark_youtube_failed(parent_id, str(exc))
        # 200 so Cloud Tasks doesn't auto-retry — bad metadata / quota
        # issues should surface to the user, not silently re-burn quota.
        return {"status": "failed", "error": str(exc)[:500]}
    finally:
        if video_tmp and os.path.exists(video_tmp):
            try:
                os.unlink(video_tmp)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Path-level YouTube publishing — stitch every completed video across every
# topic in a learning path into one MP4 and publish it as a single video
# with subtopic-derived chapters. Mirrors the per-session flow above but
# keyed by learning_paths.id.
# ---------------------------------------------------------------------------


def _synthesize_path_outline(
    path_title: str,
    sections: list[dict],
    section_durations: list[float] | None = None,
) -> dict:
    """Build an outline for a stitched path. Each ordered section becomes
    one chapter; titles are prefixed with the parent path-topic so the
    YouTube chapter list groups logically (e.g. `Hashing — Open
    addressing`).

    `section_durations` aligns 1:1 with `sections` and populates
    `actual_seconds` so chapter timestamps reflect the real MP4 timeline.
    """
    outline_sections: list[dict] = []
    for i, s in enumerate(sections):
        topic_title = (s.get("topic_title") or "").strip()
        sub_title = (s.get("subtopic_title") or f"Section {i + 1}").strip()
        title = f"{topic_title} — {sub_title}" if topic_title else sub_title
        section = {
            "title": title,
            "kind": s.get("section_kind") or "lecture",
            "key_concepts": [],
            "target_minutes": 2.0,
        }
        if section_durations and i < len(section_durations) and section_durations[i] > 0:
            section["actual_seconds"] = float(section_durations[i])
        outline_sections.append(section)
    return {
        "title": path_title,
        "narrative_arc": (
            f"A {len(outline_sections)}-part walkthrough covering the "
            f"{path_title} learning path end-to-end."
        ),
        "sections": outline_sections,
    }


def _path_assets_response(path_id: str, state: dict) -> dict:
    """Shape the path-level YouTube asset payload for the frontend."""
    metadata = state.get("youtube_metadata") or {}
    return {
        "path_id": path_id,
        "title_path": state.get("title"),
        "final_video_url": state.get("final_video_url"),
        "title": metadata.get("title"),
        "description": metadata.get("description"),
        "tags": metadata.get("tags") or [],
        "chapters": metadata.get("chapters") or [],
        "status": state.get("youtube_status"),
        "youtube_url": state.get("youtube_url"),
        "youtube_video_id": state.get("youtube_video_id"),
        "error": state.get("youtube_error"),
        "published_at": (
            state["youtube_published_at"].isoformat()
            if state.get("youtube_published_at") else None
        ),
    }


@app.post("/api/paths/{path_id}/compose")
async def compose_path_videos(path_id: str, request: Request):
    """Stitch every completed subtopic video across every topic in a
    learning path into one MP4. Order is path-topic order, then
    subtopic_index within each topic.

    Optional JSON body: `{"include_hook": bool}` — defaults to True. When
    False, the first topic's hook is NOT prepended.

    Persists `final_video_url` + a synthesized outline on the path row so
    the YouTube prepare/publish flow can reuse them."""
    user = get_current_user(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    include_hook = bool(body.get("include_hook", True)) if isinstance(body, dict) else True
    if not RENDER_SERVICE_URL:
        raise HTTPException(
            status_code=503, detail="Renderer service is not configured.",
        )

    sections = await get_path_section_videos_in_order(path_id, user["sub"])
    if sections is None:
        raise HTTPException(status_code=404, detail="Path not found")
    if len(sections) < 2:
        raise HTTPException(
            status_code=400,
            detail=(
                "Need at least 2 completed videos across the path before "
                "stitching."
            ),
        )

    state = await get_path_youtube_state(path_id, user["sub"])
    if state and state.get("youtube_status") in ("pending", "uploading"):
        raise HTTPException(
            status_code=409,
            detail=(
                "A YouTube publish is in flight for this path — wait for "
                "it to finish before re-stitching."
            ),
        )

    section_video_urls = [
        {
            "subtopic_index": s["subtopic_index"],
            "section_kind": s.get("section_kind"),
            "video_url": s["video_url"],
        }
        for s in sections
    ]

    # Prepend the first topic's hook (if any AND user opted in) — one
    # opener per published path video, not one per topic. Per-topic hooks
    # would feel repetitive since the viewer is already committed by the
    # time the second topic plays.
    hook_url = (
        await get_first_topic_hook_url(path_id, user["sub"])
        if include_hook else None
    )
    if hook_url:
        section_video_urls.insert(0, {
            "subtopic_index": -1,
            "section_kind": "hook",
            "video_url": hook_url,
        })

    headers = {"Content-Type": "application/json"}
    if "run.app" in RENDER_SERVICE_URL:
        headers["Authorization"] = f"Bearer {_get_auth_token(RENDER_SERVICE_URL)}"

    logger.info(
        "[compose] path_id=%s stitching %d sections (hook=%s, include_hook=%s)",
        path_id, len(sections), "yes" if hook_url else "no", include_hook,
    )
    try:
        async with httpx.AsyncClient(timeout=600, headers=headers) as client:
            resp = await client.post(
                f"{RENDER_SERVICE_URL}/compose",
                json={
                    "session_id": f"path_{path_id}",
                    "section_video_urls": section_video_urls,
                },
            )
            resp.raise_for_status()
            body = resp.json()
    except httpx.HTTPError as exc:
        logger.exception("[compose] path renderer call failed path_id=%s", path_id)
        raise HTTPException(status_code=502, detail=f"Renderer failed: {exc}")

    final_url = body.get("final_video_url")
    if not final_url:
        raise HTTPException(
            status_code=502, detail="Renderer returned no final_video_url",
        )

    section_durations = [float(d) for d in (body.get("section_durations") or [])]
    path_title = (state or {}).get("title") or "Learning Path"
    outline = _synthesize_path_outline(path_title, sections, section_durations)

    await set_path_final_video_url(path_id, user["sub"], final_url)
    await set_path_outline(path_id, user["sub"], outline)

    return {
        "status": "success",
        "path_id": path_id,
        "final_video_url": final_url,
        "stitched_count": len(sections),
    }


async def _generate_and_persist_path_youtube_assets(
    path_id: str, user_id: str, outline: dict, path_title: str | None = None,
) -> dict:
    """Path-level twin of `_generate_and_persist_youtube_assets`.
    Runs Gemini metadata only — no thumbnail generation."""
    dossier = {"canonical_name": path_title} if path_title else None
    metadata = await youtube_metadata.generate_youtube_metadata(
        outline, dossier=dossier,
    )
    await set_path_youtube_assets(path_id, user_id, metadata)
    logger.info(
        "[youtube] path assets prepared path_id=%s tags=%d hashtags=%d",
        path_id,
        len(metadata.get("tags", [])), len(metadata.get("hashtags", [])),
    )
    return {**metadata, "thumbnail_url": None}


@app.post("/api/paths/{path_id}/prepare-youtube")
async def prepare_path_youtube_assets(
    path_id: str, request: Request, regenerate: bool = False,
):
    """Generate YouTube title/description/tags from the path's stitched
    outline. Chapters reflect each subtopic across the whole path."""
    user = get_current_user(request)
    require_admin(user)
    state = await get_path_youtube_state(path_id, user["sub"])
    if state is None:
        raise HTTPException(status_code=404, detail="Path not found")
    if not state.get("final_video_url"):
        raise HTTPException(
            status_code=409,
            detail="Path is not stitched yet — call /compose first.",
        )
    if state.get("youtube_status") in ("pending", "uploading"):
        raise HTTPException(
            status_code=409,
            detail="A publish is already in flight; wait for it to finish.",
        )

    have_metadata = bool(state.get("youtube_metadata"))
    if have_metadata and not regenerate:
        return _path_assets_response(path_id, state)

    outline = await get_path_outline(path_id, user["sub"])
    if outline is None:
        raise HTTPException(
            status_code=409,
            detail="No persisted outline — re-run /compose to rebuild it.",
        )

    try:
        await _generate_and_persist_path_youtube_assets(
            path_id, user["sub"], outline, state.get("title"),
        )
    except Exception as exc:
        logger.exception("[youtube] path prepare failed path_id=%s: %s", path_id, exc)
        raise HTTPException(status_code=500, detail=f"Asset generation failed: {exc}")

    fresh = await get_path_youtube_state(path_id, user["sub"])
    return _path_assets_response(path_id, fresh or state)


@app.get("/api/paths/{path_id}/youtube-assets")
async def get_path_youtube_assets(path_id: str, request: Request):
    user = get_current_user(request)
    require_admin(user)
    state = await get_path_youtube_state(path_id, user["sub"])
    if state is None:
        raise HTTPException(status_code=404, detail="Path not found")
    return _path_assets_response(path_id, state)


@app.post("/api/paths/{path_id}/publish-youtube")
async def publish_path_to_youtube(
    path_id: str, request: Request, force: bool = False,
):
    """Publish a stitched path to YouTube.

    Pass `?force=true` to re-publish a path whose `youtube_status` is
    already 'published' (or to recover from manually-edited DB rows).
    Force resets `youtube_video_id`, `youtube_url`, and `youtube_published_at`
    so the next upload writes a fresh row instead of being short-circuited.
    Force is still refused while a publish is actually in flight
    ('pending'/'uploading')."""
    user = get_current_user(request)
    require_admin(user)
    if not youtube_publisher.is_configured():
        raise HTTPException(
            status_code=503,
            detail="YouTube publishing is not configured on this server.",
        )

    state = await get_path_youtube_state(path_id, user["sub"])
    if state is None:
        raise HTTPException(status_code=404, detail="Path not found")
    if not state.get("final_video_url"):
        raise HTTPException(
            status_code=409,
            detail="Path is not stitched yet — call /compose first.",
        )
    if state.get("youtube_status") in ("pending", "uploading"):
        return {"status": state["youtube_status"], "path_id": path_id}
    if state.get("youtube_status") == "published" and not force:
        # Already published. Caller must opt in via ?force=true to overwrite.
        return {
            "status": "published",
            "path_id": path_id,
            "youtube_url": state.get("youtube_url"),
            "youtube_video_id": state.get("youtube_video_id"),
            "hint": (
                "Already published. Pass ?force=true to upload a fresh "
                "video to YouTube."
            ),
        }

    claimed = await claim_path_youtube_publish_slot(
        path_id, user["sub"], force=force,
    )
    if not claimed:
        # Diagnose why the claim failed so the caller doesn't have to
        # spelunk the DB. Three real failure modes:
        #   1. Row vanished mid-flight (deleted between get + claim) → 404
        #   2. final_video_url got nulled mid-flight → 409
        #   3. status moved to pending/uploading via a concurrent caller
        #      → return that status
        fresh = await get_path_youtube_state(path_id, user["sub"])
        if fresh is None:
            raise HTTPException(
                status_code=404,
                detail="Path not found (may have been deleted).",
            )
        if not fresh.get("final_video_url"):
            raise HTTPException(
                status_code=409,
                detail="Path's final_video_url is missing — re-run /compose.",
            )
        current_status = fresh.get("youtube_status")
        logger.warning(
            "[youtube] path claim failed path_id=%s status=%r force=%s",
            path_id, current_status, force,
        )
        if current_status in ("pending", "uploading"):
            return {"status": current_status, "path_id": path_id}
        # Anything else (e.g. an unexpected status string the user wrote
        # manually) — surface it explicitly instead of returning 'unknown'.
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot claim publish slot — current youtube_status is "
                f"{current_status!r}. Pass ?force=true to override, or "
                "reset the row manually."
            ),
        )

    await enqueue_path_youtube_publish_task(path_id)
    logger.info(
        "[youtube] path publish enqueued path_id=%s force=%s", path_id, force,
    )
    return {"status": "pending", "path_id": path_id}


@app.get("/api/paths/{path_id}/youtube-status")
async def get_path_youtube_publish_status(path_id: str, request: Request):
    user = get_current_user(request)
    require_admin(user)
    state = await get_path_youtube_state(path_id, user["sub"])
    if state is None:
        raise HTTPException(status_code=404, detail="Path not found")
    return {
        "path_id": path_id,
        "status": state.get("youtube_status"),
        "youtube_url": state.get("youtube_url"),
        "youtube_video_id": state.get("youtube_video_id"),
        "error": state.get("youtube_error"),
        "published_at": (
            state["youtube_published_at"].isoformat()
            if state.get("youtube_published_at") else None
        ),
    }


class PathYoutubePublishTaskRequest(BaseModel):
    path_id: str


@app.post("/youtube/path-publish-task")
async def path_youtube_publish_task(req: PathYoutubePublishTaskRequest):
    """Cloud Tasks handler — uploads a path's stitched MP4 to YouTube.
    Mirrors `youtube_publish_task` but keyed by learning_paths.id."""
    path_id = req.path_id
    logger.info("[youtube] path publish-task start path_id=%s", path_id)

    claimed = await claim_path_youtube_uploading(path_id)
    if not claimed:
        logger.info(
            "[youtube] path publish-task skipped (slot not claimed) path_id=%s",
            path_id,
        )
        return {"status": "skipped"}

    import tempfile

    state = await get_path_youtube_state_by_id(path_id)
    if state is None or not state.get("final_video_url"):
        await mark_path_youtube_failed(path_id, "Path or final_video_url missing")
        raise HTTPException(status_code=404, detail="Path not found")

    video_tmp: str | None = None
    try:
        metadata = state.get("youtube_metadata")
        if not metadata:
            outline = state.get("outline")
            if not outline:
                await mark_path_youtube_failed(
                    path_id, "No persisted outline for this path",
                )
                return {"status": "failed", "error": "no_outline"}
            generated = await _generate_and_persist_path_youtube_assets(
                path_id, state["user_id"], outline, state.get("title"),
            )
            metadata = {
                "title": generated["title"],
                "description": generated["description"],
                "tags": generated["tags"],
                "chapters": generated.get("chapters", []),
            }

        video_fd, video_tmp = tempfile.mkstemp(suffix=".mp4")
        os.close(video_fd)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=30, read=600, write=30, pool=60),
        ) as client:
            async with client.stream("GET", state["final_video_url"]) as r:
                r.raise_for_status()
                with open(video_tmp, "wb") as f:
                    async for chunk in r.aiter_bytes(8 * 1024 * 1024):
                        f.write(chunk)
        logger.info(
            "[youtube] path mp4 staged path_id=%s bytes=%d",
            path_id, os.path.getsize(video_tmp),
        )

        result = await youtube_publisher.upload_video(
            video_tmp,
            title=metadata["title"],
            description=metadata["description"],
            tags=metadata.get("tags") or [],
            thumbnail_path=None,
        )

        await mark_path_youtube_published(
            path_id,
            youtube_video_id=result.video_id,
            youtube_url=result.url,
            metadata=metadata,
        )
        logger.info(
            "[youtube] path publish-task done path_id=%s video_id=%s",
            path_id, result.video_id,
        )
        return {"status": "published", "youtube_url": result.url}
    except Exception as exc:
        logger.exception(
            "[youtube] path publish-task failed path_id=%s: %s", path_id, exc,
        )
        await mark_path_youtube_failed(path_id, str(exc))
        return {"status": "failed", "error": str(exc)[:500]}
    finally:
        if video_tmp and os.path.exists(video_tmp):
            try:
                os.unlink(video_tmp)
            except OSError:
                pass


@app.websocket("/ws/status/{session_id}")
async def status_ws(ws: WebSocket, session_id: str):
    """Stream generation status updates to the frontend by polling the DB
    (replaces the old in-memory `sessions` dict — survives API restarts and
    works across multiple API instances)."""
    await ws.accept()
    try:
        while True:
            state = await get_session_status(session_id)
            if state is None:
                await ws.send_json({"stage": "unknown"})
                break
            await ws.send_json(state)
            if state["stage"] in ("completed", "failed"):
                break
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        pass


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


async def run_pipeline(
    video_id: str, topic: str,
    user_id: str | None = None,
    is_admin: bool = False,
) -> None:
    """Phase 1: research subtopics. Phase 2: enqueue subtopic tasks.

    Each subtopic processing task is dispatched via Cloud Tasks (or direct HTTP
    fallback). Per-subtopic stage updates are written to the DB by the agents
    service. Parent finalization (status='completed'/'failed' + history write)
    is performed by the agents endpoint when the last subtopic settles, since
    this background coroutine returns as soon as enqueue finishes.
    """
    try:
        await update_session_stage(video_id, "researching", "Researching subtopics...")

        async with httpx.AsyncClient(timeout=300, headers=_auth_headers()) as client:
            resp = await client.post(
                f"{AGENTS_URL}/research", json={"topic": topic},
            )
        research_result = resp.json()

        if research_result.get("status") == "error" or not research_result.get("subtopics"):
            error = research_result.get("error", "No subtopics generated")
            await mark_failed(video_id, error)
            return

        subtopics = research_result["subtopics"]

        # Insert one child row per subtopic so the WebSocket sees the full
        # ordered list immediately in `pending` state.
        for i, st in enumerate(subtopics):
            title = st.get("subtopic_title", f"Subtopic {i + 1}")
            await create_subtopic_record(
                parent_id=video_id, subtopic_title=title, subtopic_index=i,
            )

        await update_session_stage(video_id, "generating", "Generating videos...")

        # Enqueue the opening hook in parallel with the subtopic tasks. The
        # hook gets the curriculum JSON so hook_writer can name the actual
        # sub-concepts the viewer is about to learn (concrete > generic).
        # Best-effort: hook failures never fail the parent video.
        # Admin-only: hooks are primarily a YouTube-publish feature (also
        # admin-only), and the hook pipeline is meaningful extra LLM cost
        # per generation. Non-admins skip it entirely.
        if is_admin:
            await enqueue_hook_task(
                video_id=video_id, topic=topic, mode="lecture",
                curriculum_summary=json.dumps(subtopics),
            )

        # Enqueue each subtopic. Cloud Tasks dispatches them at the queue's
        # configured concurrency (default 8); the agents service finalizes the
        # parent when the last subtopic completes.
        for i, st in enumerate(subtopics):
            await enqueue_subtopic_task(
                video_id=video_id,
                subtopic_data={**st, "user_id": user_id, "topic": topic},
                index=i,
            )

    except Exception as exc:
        logger.exception("run_pipeline failed for video_id=%s: %s", video_id, exc)
        await mark_failed(video_id, str(exc))


# ---------------------------------------------------------------------------
# Public endpoints
# ---------------------------------------------------------------------------


@app.get("/api/videos")
async def list_videos():
    """Return all completed videos (public gallery)."""
    return await get_all_videos()


@app.get("/health")
async def health():
    return {"status": "ok"}
