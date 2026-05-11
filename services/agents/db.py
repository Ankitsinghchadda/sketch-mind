"""Lightweight DB writer for the agents service.

Mirrors the connection pattern used by services/api/database.py so the same
Cloud SQL Unix socket / TCP host wiring works in production and local dev.
Agents writes per-stage progress to the `videos` table (the source of truth
the API's WebSocket reads from) and finalizes the parent + search history
when the last sibling subtopic settles.
"""
from __future__ import annotations

import logging
import os
import uuid

import asyncpg
import httpx

logger = logging.getLogger(__name__)

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "sketchmind")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "changeme")
DB_UNIX_SOCKET = os.getenv("DB_UNIX_SOCKET", "")

RENDER_URL = os.getenv("RENDER_SERVICE_URL", "")

pool: asyncpg.Pool | None = None


async def init_db() -> None:
    """Create connection pool. Schema is owned by the API service — agents
    only reads/writes to existing tables."""
    global pool
    connect_kwargs: dict = dict(
        database=DB_NAME, user=DB_USER, password=DB_PASS,
        min_size=1, max_size=4,
    )
    if DB_UNIX_SOCKET:
        connect_kwargs["host"] = DB_UNIX_SOCKET
    else:
        connect_kwargs["host"] = DB_HOST
        connect_kwargs["port"] = DB_PORT
    pool = await asyncpg.create_pool(**connect_kwargs)
    logger.info("agents DB pool ready")


async def close_db() -> None:
    if pool is not None:
        await pool.close()


async def update_subtopic_stage(
    parent_id: str, index: int,
    stage: str, message: str | None = None,
    video_url: str | None = None, error: str | None = None,
    manim_code: str | None = None, audio_script: str | None = None,
    bump_revision: bool = False,
) -> None:
    """Write a stage transition for one subtopic. Sets `status` + `video_url` /
    `error` columns when stage is terminal so the existing semantic-cache and
    history queries keep working unchanged.

    `manim_code` and `audio_script` persist the rendered artifacts so the
    editor flow can iterate later. `bump_revision=True` increments the row's
    revision counter — used after a successful re-render from user feedback.
    """
    fields = ["stage = $3", "message = COALESCE($4, message)"]
    params: list = [parent_id, index, stage, message]
    if stage == "completed" and video_url:
        fields += ["status = 'completed'", f"video_url = ${len(params)+1}"]
        params.append(video_url)
    elif stage == "failed":
        fields += ["status = 'failed'"]
        if error:
            fields.append(f"error = ${len(params)+1}")
            params.append(error[:2000])
    if manim_code is not None:
        fields.append(f"manim_code = ${len(params)+1}")
        params.append(manim_code)
    if audio_script is not None:
        fields.append(f"audio_script = ${len(params)+1}")
        params.append(audio_script)
    if bump_revision:
        fields.append("revision = COALESCE(revision, 0) + 1")
    sql = (
        "UPDATE videos SET " + ", ".join(fields) +
        " WHERE parent_id = $1 AND subtopic_index = $2;"
    )
    async with pool.acquire() as conn:
        await conn.execute(sql, *params)


async def get_parent_for_hook(parent_id: str) -> dict | None:
    """Read the minimal parent fields the post-finalize hook trigger needs.

    Returns: {topic, video_type, status, hook_stage, hook_video_url} or None
    if the row doesn't exist. The trigger uses this to:
      - skip if the parent failed (status='failed')
      - skip if a hook already exists or is in flight
      - pass topic + mode into the hook pipeline
    """
    if pool is None:
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topic, COALESCE(video_type, 'lecture') AS video_type, "
            "       status, hook_stage, hook_video_url "
            "FROM videos WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        return dict(row) if row else None


async def update_hook_stage(
    video_id: str, stage: str, message: str | None = None,
) -> None:
    """Write a hook-pipeline stage transition to the parent video row.

    The hook is best-effort: a failed hook MUST NOT mark the parent
    video as failed. So this writes ONLY hook_stage / hook_message and
    never touches the row's primary `status`/`stage` fields.
    """
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET hook_stage = $2, "
            "       hook_message = COALESCE($3, hook_message) "
            "WHERE id = $1 AND parent_id IS NULL;",
            video_id, stage, message,
        )


async def set_hook_video_url(
    video_id: str, url: str, audio_script: str | None = None,
) -> None:
    """Mark the hook as completed and persist the rendered MP4 URL +
    optional audio script. Always writes to the parent row only."""
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET hook_video_url = $2, "
            "       hook_audio_script = COALESCE($3, hook_audio_script), "
            "       hook_stage = 'completed', "
            "       hook_message = 'Hook ready' "
            "WHERE id = $1 AND parent_id IS NULL;",
            video_id, url, audio_script,
        )


async def get_chapter_artifacts(parent_id: str, index: int) -> dict | None:
    """Mirror of services/api/database.py:get_chapter_artifacts — read by
    the agents-side revision flow when applying user feedback."""
    if pool is None:
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, parent_id, subtopic_index, subtopic_title,
                   section_kind, manim_code, audio_script, video_url,
                   COALESCE(revision, 0) AS revision,
                   COALESCE(video_type, 'lecture') AS video_type
            FROM videos
            WHERE parent_id = $1 AND subtopic_index = $2;
            """,
            parent_id, index,
        )
        return dict(row) if row else None


async def finalize_if_all_done(
    parent_id: str, user_id: str | None, topic: str,
) -> bool:
    """Atomically check whether every sibling subtopic for `parent_id` has
    settled (status in completed/failed); if so, mark the parent and write
    search history. No-ops if any subtopic is still processing.

    Race-safe: uses a row lock on the parent so two finishing siblings can't
    both try to finalize simultaneously. Returns True iff this call performed
    the finalization.

    For system_design parents that completed successfully, also fires the
    compositor (POST /compose to renderer) inside the transaction-locked path
    so it runs exactly once. The stitched MP4 url is written back to
    `final_video_url` on the parent row.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            parent = await conn.fetchrow(
                "SELECT status, COALESCE(video_type, 'lecture') AS video_type "
                "FROM videos WHERE id = $1 AND parent_id IS NULL "
                "FOR UPDATE;",
                parent_id,
            )
            if parent is None or parent["status"] in ("completed", "failed"):
                return False

            counts = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE status = 'completed') AS ok,
                    COUNT(*) FILTER (WHERE status = 'failed') AS fail,
                    COUNT(*) FILTER (WHERE status = 'processing') AS pending
                FROM videos WHERE parent_id = $1;
                """,
                parent_id,
            )
            if counts["pending"] > 0 or counts["total"] == 0:
                return False

            video_type = parent["video_type"]
            new_status = "completed" if counts["ok"] > 0 else "failed"

            # System-design has stricter completion rules than lecture: a
            # stitched video that is silently missing one of the 5 chapters
            # is a worse user experience than holding the parent open for
            # the user to retry the failed chapter. So we only auto-compose
            # when EVERY chapter succeeded; otherwise we park the parent in
            # an `awaiting_retry` stage and let `/retry` refire finalize.
            #
            # Lecture mode keeps the old "any success = ship it" behavior —
            # those are independent short clips, not a single long-form.
            sd_partial_failure = (
                video_type == "system_design"
                and counts["fail"] > 0
                and counts["ok"] > 0
            )
            should_compose = (
                video_type == "system_design"
                and new_status == "completed"
                and counts["fail"] == 0
            )
            # Shorts are single-video by design — there's exactly one child
            # and nothing to stitch. Promote that child's video_url to the
            # parent's `final_video_url` so the existing YouTube publish
            # flow (which keys off final_video_url) works unchanged. No
            # /compose call, no compile UX.
            should_promote_short = (
                video_type == "shorts"
                and new_status == "completed"
                and counts["fail"] == 0
                and counts["ok"] == 1
            )

            if should_compose:
                # Hold status='processing' through the stitch step so the
                # WebSocket keeps streaming progress. Compose path writes
                # status='completed' + final_video_url at the end.
                await conn.execute(
                    "UPDATE videos SET stage = 'stitching', "
                    "       message = 'Merging final video...' "
                    "WHERE id = $1;",
                    parent_id,
                )
            elif sd_partial_failure:
                # Park the parent: status stays 'processing' (so the WS
                # stays open), stage='awaiting_retry' so the UI can show a
                # clear "X of N chapters failed — retry to continue" state.
                # The per-chapter rows are already status='failed' with the
                # Retake button wired up; this is just the parent-level
                # flag.
                await conn.execute(
                    "UPDATE videos SET stage = 'awaiting_retry', "
                    "       message = $2, error = NULL "
                    "WHERE id = $1;",
                    parent_id,
                    f"{counts['fail']} of {counts['total']} chapters failed — "
                    "retry the failed chapters to assemble the final video.",
                )
                # Skip the search-history write below; this isn't terminal.
                return False
            else:
                new_stage = new_status
                new_message = (
                    "All videos ready" if new_status == "completed"
                    else "All subtopic videos failed"
                )
                new_error = None if new_status == "completed" else "All subtopic videos failed"
                if should_promote_short:
                    # Atomically copy the single child's video_url to the
                    # parent's final_video_url. Done inside the same UPDATE
                    # so an external observer never sees status='completed'
                    # without a final_video_url for shorts.
                    await conn.execute(
                        """
                        UPDATE videos AS p
                        SET status = $1,
                            stage = $2,
                            message = $3,
                            error = $4,
                            final_video_url = c.video_url
                        FROM (
                            SELECT video_url
                            FROM videos
                            WHERE parent_id = $5
                              AND status = 'completed'
                              AND video_url IS NOT NULL
                            ORDER BY subtopic_index
                            LIMIT 1
                        ) c
                        WHERE p.id = $5;
                        """,
                        new_status, new_stage, new_message, new_error, parent_id,
                    )
                else:
                    await conn.execute(
                        "UPDATE videos SET status = $1, stage = $2, message = $3, error = $4 "
                        "WHERE id = $5;",
                        new_status, new_stage, new_message, new_error, parent_id,
                    )

            # Search-history write is gated on the FINAL terminal state. For
            # lecture mode that's now; for system-design we defer to the
            # post-compose path below. Both 'completed' and 'failed' are
            # terminal so the user sees the outcome in /api/history.
            if user_id and not should_compose:
                terminal_status = new_status if new_status in ("completed", "failed") else None
                if terminal_status:
                    # UPSERT — reconciles with the eager 'processing' row
                    # the API service writes at submission. The unique
                    # index is partial on session_id IS NOT NULL, which we
                    # always supply here.
                    await conn.execute(
                        "INSERT INTO search_history (id, user_id, topic, session_id, status) "
                        "VALUES ($1, $2, $3, $4, $5) "
                        "ON CONFLICT (user_id, session_id) "
                        "WHERE session_id IS NOT NULL "
                        "DO UPDATE SET status = EXCLUDED.status, topic = EXCLUDED.topic;",
                        uuid.uuid4().hex[:12], user_id, topic, parent_id,
                        terminal_status,
                    )

    # Compose runs OUTSIDE the transaction (HTTP call to renderer can take
    # tens of seconds; we don't want to hold a row lock that long). The
    # `FOR UPDATE` already serialized us as the unique caller for this parent,
    # so we know this code runs at most once per parent.
    if should_compose:
        compose_ok = False
        try:
            await _compose_and_persist(parent_id)
            compose_ok = True
        except Exception as exc:
            logger.exception(
                "[compose] parent_id=%s failed: %s", parent_id, exc,
            )

        # Whether compose succeeded or not, flip the parent to 'completed' so
        # the WebSocket exits its polling loop. If compose failed, the user
        # still has the per-chapter videos and `final_video_url` stays NULL.
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE videos SET status = 'completed', stage = 'completed', "
                "       message = $1 "
                "WHERE id = $2;",
                "All videos ready" if compose_ok
                else "All chapters ready (final stitch failed — viewing per-chapter)",
                parent_id,
            )
            if user_id:
                # UPSERT — reconciles with the eager 'processing' row
                # the API service writes at submission. The unique index
                # is partial on session_id IS NOT NULL, which we always
                # supply here.
                await conn.execute(
                    "INSERT INTO search_history (id, user_id, topic, session_id, status) "
                    "VALUES ($1, $2, $3, $4, 'completed') "
                    "ON CONFLICT (user_id, session_id) "
                    "WHERE session_id IS NOT NULL "
                    "DO UPDATE SET status = 'completed', topic = EXCLUDED.topic;",
                    uuid.uuid4().hex[:12], user_id, topic, parent_id,
                )

    return True


async def _compose_and_persist(parent_id: str) -> None:
    """Pull all completed children for a system-design parent (ordered by
    subtopic_index), POST them to the renderer's /compose endpoint, and write
    the stitched MP4 url back to the parent row.

    Auth: Cloud Run service-to-service uses an OIDC ID token. The check
    mirrors render_tool.py — only attach a Bearer token when the URL looks
    like a Cloud Run audience.
    """
    if not RENDER_URL:
        logger.warning("[compose] RENDER_SERVICE_URL not set — skipping compose")
        return

    async with pool.acquire() as conn:
        children = await conn.fetch(
            """
            SELECT subtopic_index, section_kind, video_url
            FROM videos
            WHERE parent_id = $1
              AND status = 'completed'
              AND video_url IS NOT NULL
            ORDER BY subtopic_index;
            """,
            parent_id,
        )
        total = await conn.fetchval(
            "SELECT COUNT(*) FROM videos WHERE parent_id = $1;",
            parent_id,
        )

    if not children:
        logger.warning("[compose] parent_id=%s has no completed children", parent_id)
        return

    # Defense-in-depth: if children count doesn't match total, refuse to
    # stitch a partial video. `finalize_if_all_done` already gates this for
    # system_design, but a manual or future-buggy caller shouldn't be able
    # to silently produce a video that's missing chapters — the user sees
    # description timestamps that promise content the MP4 doesn't deliver.
    if total is not None and len(children) != total:
        logger.error(
            "[compose] parent_id=%s aborting: %d completed of %d total — "
            "would produce a partial video. Caller should retry failed "
            "chapters first.",
            parent_id, len(children), total,
        )
        return

    section_video_urls = [
        {
            "subtopic_index": c["subtopic_index"],
            "section_kind": c["section_kind"],
            "video_url": c["video_url"],
        }
        for c in children
    ]

    headers = {"Content-Type": "application/json"}
    if RENDER_URL and "run.app" in RENDER_URL:
        # Lazy-import to keep these out of the local-dev path.
        import google.auth.transport.requests
        import google.oauth2.id_token
        auth_req = google.auth.transport.requests.Request()
        token = google.oauth2.id_token.fetch_id_token(auth_req, RENDER_URL)
        headers["Authorization"] = f"Bearer {token}"

    logger.info(
        "[compose] parent_id=%s stitching %d sections", parent_id, len(section_video_urls),
    )
    async with httpx.AsyncClient(timeout=300, headers=headers) as client:
        resp = await client.post(
            f"{RENDER_URL}/compose",
            json={
                "session_id": parent_id,
                "section_video_urls": section_video_urls,
            },
        )
        resp.raise_for_status()
        body = resp.json()

    final_url = body.get("final_video_url")
    if not final_url:
        logger.error("[compose] parent_id=%s: renderer returned no final_video_url: %s", parent_id, body)
        return

    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET final_video_url = $1 "
            "WHERE id = $2 AND parent_id IS NULL;",
            final_url, parent_id,
        )
    logger.info("[compose] parent_id=%s final_video_url=%s", parent_id, final_url)
