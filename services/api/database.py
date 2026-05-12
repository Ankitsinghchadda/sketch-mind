"""Cloud SQL PostgreSQL database layer with pgvector semantic cache."""

import json
import logging
import os
import uuid

import asyncpg

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "sketchmind")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASS = os.getenv("DB_PASS", "changeme")
DB_UNIX_SOCKET = os.getenv("DB_UNIX_SOCKET", "")

SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.78"))

pool: asyncpg.Pool | None = None


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

async def init_db() -> None:
    """Create connection pool and ensure tables + pgvector extension exist."""
    global pool
    connect_kwargs: dict = dict(
        database=DB_NAME, user=DB_USER, password=DB_PASS,
        min_size=2, max_size=10,
    )
    if DB_UNIX_SOCKET:
        connect_kwargs["host"] = DB_UNIX_SOCKET
    else:
        connect_kwargs["host"] = DB_HOST
        connect_kwargs["port"] = DB_PORT

    pool = await asyncpg.create_pool(**connect_kwargs)

    async with pool.acquire() as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id              TEXT PRIMARY KEY,
                topic           TEXT NOT NULL,
                embedding       vector(768),
                video_url       TEXT,
                status          TEXT DEFAULT 'processing',
                error           TEXT,
                created_at      TIMESTAMPTZ DEFAULT now()
            );
        """)
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_videos_embedding_hnsw
            ON videos USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64);
        """)

        # `users` must exist before the videos ALTER below that adds
        # `created_by_user_id TEXT REFERENCES users(id)`. On a fresh DB the
        # ALTER fails otherwise. Idempotent CREATE so reruns are no-ops.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id          TEXT PRIMARY KEY,
                google_id   TEXT UNIQUE NOT NULL,
                name        TEXT NOT NULL,
                email       TEXT UNIQUE NOT NULL,
                avatar_url  TEXT,
                is_admin    BOOLEAN NOT NULL DEFAULT FALSE,
                created_at  TIMESTAMPTZ DEFAULT now()
            );
        """)
        await conn.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin "
            "BOOLEAN NOT NULL DEFAULT FALSE;"
        )

        # Parent-child multi-video columns (added via ALTER for backwards compat).
        # `stage` and `message` carry the queue-pipeline progress that the
        # WebSocket reads — replaces the old in-memory `sessions` dict.
        # `video_type` discriminates lecture (existing /api/generate flow) from
        # system_design (new long-form flow); `section_kind` tags each child of a
        # system-design parent; `final_video_url` holds the stitched MP4 on the
        # parent row.
        for col, typedef in [
            ("subtopic_title", "TEXT"),
            ("parent_id", "TEXT"),
            ("subtopic_index", "INTEGER"),
            ("stage", "TEXT"),
            ("message", "TEXT"),
            ("video_type", "TEXT DEFAULT 'lecture'"),
            ("section_kind", "TEXT"),
            ("final_video_url", "TEXT"),
            # Revision support: persist the rendered artifacts so the
            # editor agent can iterate on user feedback without re-running
            # the full scriptwriter → manim_generator → narrator pipeline.
            ("manim_code", "TEXT"),
            ("audio_script", "TEXT"),
            ("revision", "INTEGER DEFAULT 0"),
            # System-design parent rows persist their generated outline so a
            # later /retry call can rebuild the failed chapter's subtopic_data
            # without re-running generate_system_design_outline (which would
            # produce a slightly different narrative_arc and break cohesion
            # with the already-rendered chapters).
            ("outline", "JSONB"),
            # Topic dossier: structured fact pack produced before the outline
            # so chapters/YouTube/thumbnail prompts ground in real components
            # rather than generic distributed-systems boilerplate. Persisted
            # alongside the outline so revise/retry endpoints reuse it
            # without re-paying the Gemini call.
            ("topic_dossier", "JSONB"),
            # YouTube publishing — manual button on /system-design/[id]
            # uploads the stitched MP4 to a single platform-owned channel.
            # Status flow: NULL -> 'pending' -> 'uploading' -> 'published' | 'failed'.
            ("youtube_status", "TEXT"),
            ("youtube_video_id", "TEXT"),
            ("youtube_url", "TEXT"),
            ("youtube_thumbnail_url", "TEXT"),
            ("youtube_metadata", "JSONB"),
            ("youtube_error", "TEXT"),
            ("youtube_published_at", "TIMESTAMPTZ"),
            # Opening hook — short YouTube-style "Problem-Agitator-Solution"
            # opener generated in parallel with the main video and prepended
            # at YouTube-compile time. Stored on the parent row only;
            # subtopic rows leave these NULL. Best-effort: a failed hook
            # never fails the parent video.
            ("hook_video_url", "TEXT"),
            ("hook_stage", "TEXT"),
            ("hook_message", "TEXT"),
            ("hook_audio_script", "TEXT"),
            # Per-user lifetime quota: set ONLY when /api/generate creates
            # a fresh session for an authed user (NULL for cached hits,
            # anonymous calls, system-design, shorts, and path-topic
            # kickoffs — those don't count toward the quota).
            ("created_by_user_id", "TEXT REFERENCES users(id) ON DELETE SET NULL"),
        ]:
            await conn.execute(
                f"ALTER TABLE videos ADD COLUMN IF NOT EXISTS {col} {typedef};"
            )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_videos_parent_index "
            "ON videos (parent_id, subtopic_index) WHERE parent_id IS NOT NULL;"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_videos_type "
            "ON videos (video_type) WHERE parent_id IS NULL;"
        )
        # Quota count lookup: count_user_fresh_videos() filters on this.
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_videos_user_quota "
            "ON videos (created_by_user_id) WHERE created_by_user_id IS NOT NULL;"
        )

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS search_history (
                id          TEXT PRIMARY KEY,
                user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                topic       TEXT NOT NULL,
                session_id  TEXT,
                status      TEXT DEFAULT 'processing',
                created_at  TIMESTAMPTZ DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS idx_search_history_user
            ON search_history (user_id, created_at DESC);
        """)

        # One-time backfill: collapse pre-existing duplicate
        # (user_id, session_id) rows so the unique index below can be
        # created. Old code allowed multiple history rows per session
        # (e.g. multiple cache-hits, or processing + completed pairs).
        # We keep the "best" row per group: 'completed' wins over
        # 'failed' wins over 'processing'; ties broken by newest first.
        # Idempotent — once the index exists, dupes can't reappear.
        await conn.execute("""
            DELETE FROM search_history
            WHERE id IN (
                SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (
                        PARTITION BY user_id, session_id
                        ORDER BY
                            CASE status
                                WHEN 'completed' THEN 0
                                WHEN 'failed' THEN 1
                                ELSE 2
                            END,
                            created_at DESC
                    ) AS rn
                    FROM search_history
                    WHERE session_id IS NOT NULL
                ) ranked
                WHERE rn > 1
            );
        """)

        # One history row per (user, session) so eager submission-time
        # writes can be UPSERTed by the finalize step instead of
        # producing dupes. Partial unique index excludes rows without a
        # session_id (legacy rows / cache-hit-without-session).
        await conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_search_history_user_session "
            "ON search_history (user_id, session_id) WHERE session_id IS NOT NULL;"
        )

        # Learning paths: ordered list of topics, each generated as a video,
        # gated sequentially in the UI (next unlocks when previous is marked done).
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS learning_paths (
                id            TEXT PRIMARY KEY,
                user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title         TEXT NOT NULL,
                topics        JSONB NOT NULL,
                current_index INTEGER DEFAULT 0,
                created_at    TIMESTAMPTZ DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS idx_learning_paths_user
            ON learning_paths (user_id, created_at DESC);
        """)

        # title_embedding for L2 fuzzy per-user dedupe + L3 cross-user syllabus cache.
        await conn.execute(
            "ALTER TABLE learning_paths ADD COLUMN IF NOT EXISTS title_embedding vector(768);"
        )

        # Path-level YouTube publishing: a path's videos can be stitched
        # together end-to-end and published as a single MP4. Mirrors the
        # `videos.youtube_*` columns but keyed by path id. Status flow:
        # NULL -> 'pending' -> 'uploading' -> 'published' | 'failed'.
        for col, typedef in [
            ("final_video_url", "TEXT"),
            ("outline", "JSONB"),
            ("youtube_status", "TEXT"),
            ("youtube_video_id", "TEXT"),
            ("youtube_url", "TEXT"),
            ("youtube_metadata", "JSONB"),
            ("youtube_error", "TEXT"),
            ("youtube_published_at", "TIMESTAMPTZ"),
        ]:
            await conn.execute(
                f"ALTER TABLE learning_paths ADD COLUMN IF NOT EXISTS {col} {typedef};"
            )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_learning_paths_user_lower_title "
            "ON learning_paths (user_id, LOWER(title));"
        )
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_learning_paths_embedding_hnsw
            ON learning_paths USING hnsw (title_embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64);
        """)

        # Exact-text fast-path index for path-topic cache lookups.
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_videos_lower_topic_completed_parents "
            "ON videos (LOWER(topic)) WHERE status = 'completed' AND parent_id IS NULL;"
        )

        # Quizzes: one quiz per parent video session, shared across users.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS quizzes (
                session_id  TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                questions   JSONB NOT NULL,
                created_at  TIMESTAMPTZ DEFAULT now()
            );
        """)

        # Waitlist: signed-in users who hit a lifetime quota and want full
        # access. UNIQUE(user_id) makes re-joins idempotent — clicking
        # "Join" twice updates the existing row's note/source instead of
        # spawning duplicates.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS waitlist (
                id            TEXT PRIMARY KEY,
                user_id       TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                email         TEXT NOT NULL,
                source        TEXT NOT NULL,
                note          TEXT,
                status        TEXT NOT NULL DEFAULT 'pending',
                created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
                contacted_at  TIMESTAMPTZ
            );
        """)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_waitlist_status_created "
            "ON waitlist (status, created_at DESC);"
        )

        # One-time backfill: rewrite GCS JSON-API self-link URLs
        # (https://storage.googleapis.com/storage/v1/b/<bucket>/o/<encoded-path>)
        # that older renderer code persisted into the playable direct-download
        # form (https://storage.googleapis.com/<bucket>/<decoded-path>). The
        # JSON-API form returns object metadata, not bytes, so <video> tags
        # never load. Idempotent — the WHERE clause filters to only the bad
        # rows, so subsequent boots are no-ops.
        for col in ("video_url", "final_video_url", "hook_video_url"):
            await conn.execute(f"""
                UPDATE videos
                SET {col} = regexp_replace(
                    replace({col}, '%2F', '/'),
                    '^https://storage\\.googleapis\\.com/storage/v1/b/([^/]+)/o/(.+)$',
                    'https://storage.googleapis.com/\\1/\\2'
                )
                WHERE {col} LIKE 'https://storage.googleapis.com/storage/v1/b/%';
            """)


# ---------------------------------------------------------------------------
# Semantic cache
# ---------------------------------------------------------------------------

async def check_semantic_cache(
    embedding: list[float],
    video_type: str = "lecture",
    threshold: float | None = None,
) -> dict | None:
    """Return completed videos if a semantically similar topic exists.

    Filtered by `video_type` so the system-design cache and the lecture cache
    don't bleed into each other.

    `threshold` overrides the global SIMILARITY_THRESHOLD — useful for
    domains where the embedding signal is dominated by a stable prefix
    (e.g. system design, where "Design Twitter" and "Design WhatsApp" both
    cluster around "Design <product>"). Pass a tighter value (~0.92) for
    those domains so distinct proper nouns don't collide.
    """
    effective_threshold = SIMILARITY_THRESHOLD if threshold is None else threshold
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, topic, video_url, final_video_url, hook_video_url,
                   1 - (embedding <=> $1::vector) AS similarity
            FROM videos
            WHERE status = 'completed'
              AND parent_id IS NULL
              AND COALESCE(video_type, 'lecture') = $2
            ORDER BY embedding <=> $1::vector
            LIMIT 1;
            """,
            str(embedding), video_type,
        )
        if row:
            logger.info(
                "Cache lookup [%s]: best match topic=%r similarity=%.4f threshold=%.2f hit=%s",
                video_type, row["topic"], float(row["similarity"]),
                effective_threshold, row["similarity"] >= effective_threshold,
            )
        else:
            logger.info("Cache lookup [%s]: no completed videos found", video_type)

        if not (row and row["similarity"] >= effective_threshold):
            return None

        parent_id = row["id"]
        children = await conn.fetch(
            """
            SELECT subtopic_title, video_url, subtopic_index, section_kind
            FROM videos
            WHERE parent_id = $1 AND status = 'completed' AND video_url IS NOT NULL
            ORDER BY subtopic_index;
            """,
            parent_id,
        )
        if children:
            return {
                "id": parent_id,
                "topic": row["topic"],
                "videos": [dict(c) for c in children],
                "final_video_url": row["final_video_url"],
                "hook_video_url": row["hook_video_url"],
                "similarity": float(row["similarity"]),
            }
        # Legacy single-video rows with no children
        if row["video_url"]:
            return {
                "id": parent_id,
                "topic": row["topic"],
                "videos": [{
                    "subtopic_title": row["topic"],
                    "video_url": row["video_url"],
                    "subtopic_index": 0,
                }],
                "final_video_url": row["final_video_url"],
                "hook_video_url": row["hook_video_url"],
                "similarity": float(row["similarity"]),
            }
    return None


async def backfill_path_embeddings(
    embed_fn,
) -> int:
    """One-time backfill: compute title_embedding for any learning_paths row
    where it's still NULL (paths created before the embedding column existed,
    or before the dedupe code shipped).

    Idempotent — only touches NULL rows, so subsequent restarts no-op once
    every path has an embedding. Required for L2 fuzzy dedupe to see legacy
    paths and collapse near-misses (typos, paraphrases) against them.

    `embed_fn` is an async callable taking a string and returning a list[float],
    passed in to keep this module free of an embeddings-module dependency.
    Returns the number of rows backfilled.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, title FROM learning_paths "
            "WHERE title_embedding IS NULL;"
        )
        if not rows:
            return 0
        logger.info("Backfilling title_embedding for %d legacy path(s)", len(rows))
        for r in rows:
            try:
                emb = await embed_fn(r["title"])
                await conn.execute(
                    "UPDATE learning_paths SET title_embedding = $1::vector "
                    "WHERE id = $2;",
                    str(emb), r["id"],
                )
            except Exception as exc:
                logger.warning(
                    "Backfill failed for path %s (%r): %s", r["id"], r["title"], exc,
                )
        return len(rows)


async def find_completed_parent_by_topic(
    topic: str, video_type: str = "lecture",
) -> dict | None:
    """Exact case-insensitive topic match against completed parent videos.

    Cheap fast-path: zero LLM cost, zero embedding cost. Used by:
      - path-topic kick-off (lecture mode), so two users with the same
        sub-topic title share videos without paying for a Gemini
        `normalize_topic` call.
      - the /api/system-design endpoint, where proper nouns (Twitter,
        WhatsApp) are the discriminator and embeddings are too coarse to
        tell them apart reliably — exact text is the only safe match.

    `video_type` filters by the parent's discriminator so a system-design
    parent can never satisfy a lecture lookup and vice-versa.

    Returns the same shape as `check_semantic_cache` on hit, or None on miss.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, topic, video_url, final_video_url, hook_video_url
            FROM videos
            WHERE status = 'completed'
              AND parent_id IS NULL
              AND COALESCE(video_type, 'lecture') = $2
              AND LOWER(topic) = LOWER($1)
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            topic, video_type,
        )
        if not row:
            return None
        parent_id = row["id"]
        children = await conn.fetch(
            """
            SELECT subtopic_title, video_url, subtopic_index, section_kind
            FROM videos
            WHERE parent_id = $1 AND status = 'completed' AND video_url IS NOT NULL
            ORDER BY subtopic_index;
            """,
            parent_id,
        )
        if children:
            logger.info(
                "Exact-text cache hit [%s]: %r → %s",
                video_type, topic, parent_id,
            )
            return {
                "id": parent_id,
                "topic": row["topic"],
                "videos": [dict(c) for c in children],
                "final_video_url": row["final_video_url"],
                "hook_video_url": row["hook_video_url"],
            }
        if row["video_url"]:
            logger.info(
                "Exact-text cache hit (legacy) [%s]: %r → %s",
                video_type, topic, parent_id,
            )
            return {
                "id": parent_id,
                "topic": row["topic"],
                "videos": [{
                    "subtopic_title": row["topic"],
                    "video_url": row["video_url"],
                    "subtopic_index": 0,
                }],
                "final_video_url": row["final_video_url"],
                "hook_video_url": row["hook_video_url"],
            }
    return None


# ---------------------------------------------------------------------------
# Video session management
# ---------------------------------------------------------------------------

async def create_session(
    topic: str, embedding: list[float], video_type: str = "lecture",
    created_by_user_id: str | None = None,
) -> str:
    """Insert a new parent video record and return its id.

    `created_by_user_id` should be set ONLY when the request actually
    consumes the user's lifetime quota (i.e. /api/generate's fresh
    branch). Cached hits, anonymous calls, system-design, shorts, and
    path-topic kickoffs leave it NULL so they don't count.
    """
    video_id = uuid.uuid4().hex[:12]
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO videos (id, topic, embedding, status, stage, message,
                                video_type, created_by_user_id)
            VALUES ($1, $2, $3::vector, 'processing', 'starting', 'Starting...',
                    $4, $5);
            """,
            video_id, topic, str(embedding), video_type, created_by_user_id,
        )
    return video_id


async def claim_video_slot(
    user_id: str, limit: int,
    topic: str, embedding: list[float], video_type: str = "lecture",
) -> str | None:
    """Atomic count+insert under a per-user row lock.

    Without the lock, two parallel /api/generate requests both read count=N
    before either insert lands → both pass the gate → user ends up with
    N+2 fresh videos against an N+1 cap. SELECT FOR UPDATE on the user
    row serialises concurrent quota checks for the same user (the lock is
    held for the duration of the transaction; the INSERT lands and commits
    before the next waiter wakes up and re-reads count).

    Returns the new video_id if the user is under their lifetime cap, or
    None if at/over the cap. Caller raises 429 on None.
    """
    video_id = uuid.uuid4().hex[:12]
    async with pool.acquire() as conn:
        async with conn.transaction():
            # Lock the user row. Other transactions claiming a slot for
            # the same user will block here until this one commits.
            await conn.execute(
                "SELECT 1 FROM users WHERE id = $1 FOR UPDATE;", user_id,
            )
            row = await conn.fetchrow(
                """SELECT COUNT(*) AS n FROM videos
                   WHERE created_by_user_id = $1 AND parent_id IS NULL;""",
                user_id,
            )
            if int(row["n"]) >= limit:
                return None
            await conn.execute(
                """
                INSERT INTO videos (id, topic, embedding, status, stage, message,
                                    video_type, created_by_user_id)
                VALUES ($1, $2, $3::vector, 'processing', 'starting',
                        'Starting...', $4, $5);
                """,
                video_id, topic, str(embedding), video_type, user_id,
            )
    return video_id


async def create_subtopic_record(
    parent_id: str, subtopic_title: str, subtopic_index: int,
    section_kind: str | None = None,
) -> str:
    """Insert a child video record for a subtopic. Returns its id.

    `section_kind` is set for system-design children (problem | architecture |
    possible_solutions | best_solution | tradeoffs); left NULL for lecture
    subtopics so the existing flow is byte-identical."""
    child_id = uuid.uuid4().hex[:12]
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO videos
              (id, topic, status, stage, message,
               parent_id, subtopic_title, subtopic_index, section_kind)
            VALUES ($1, $2, 'processing', 'pending', 'Waiting...',
                    $3, $4, $5, $6);
            """,
            child_id, subtopic_title, parent_id, subtopic_title, subtopic_index,
            section_kind,
        )
    return child_id


async def get_parent_video_type(parent_id: str) -> str | None:
    """Read the `video_type` of a parent session. Used by the agents-side
    finalize hook to decide whether to invoke the compositor."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COALESCE(video_type, 'lecture') AS video_type "
            "FROM videos WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        return row["video_type"] if row else None


async def get_ordered_child_video_urls(parent_id: str) -> list[dict]:
    """Return all completed children of a parent, ordered by subtopic_index,
    with the fields the compositor needs."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT subtopic_index, subtopic_title, section_kind, video_url
            FROM videos
            WHERE parent_id = $1
              AND status = 'completed'
              AND video_url IS NOT NULL
            ORDER BY subtopic_index;
            """,
            parent_id,
        )
        return [dict(r) for r in rows]


async def set_parent_outline(parent_id: str, outline: dict) -> None:
    """Persist the generated outline JSON on a system-design parent row so
    the retry path can rebuild a failed chapter's subtopic_data without
    re-running the outline-generation LLM call."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET outline = $1::jsonb "
            "WHERE id = $2 AND parent_id IS NULL;",
            json.dumps(outline), parent_id,
        )


async def set_parent_dossier(parent_id: str, dossier: dict) -> None:
    """Persist the topic dossier on a system-design parent row. Called once
    at the start of `run_system_design_pipeline` and re-read by the YouTube
    asset generator so titles, hashtags, and the Imagen prompt all draw
    from the same grounding."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET topic_dossier = $1::jsonb "
            "WHERE id = $2 AND parent_id IS NULL;",
            json.dumps(dossier), parent_id,
        )


async def get_parent_dossier(parent_id: str) -> dict | None:
    """Read the persisted topic dossier from a system-design parent row.
    Returns None for legacy rows generated before this column existed —
    callers should fall back to outline-only behavior in that case."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topic_dossier FROM videos "
            "WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        if not row or row["topic_dossier"] is None:
            return None
        return (
            json.loads(row["topic_dossier"]) if isinstance(row["topic_dossier"], str)
            else row["topic_dossier"]
        )


async def get_parent_topic(parent_id: str) -> str | None:
    """Read the topic string from a parent video row."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topic FROM videos WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        return row["topic"] if row else None


async def get_parent_outline(parent_id: str) -> dict | None:
    """Read the persisted outline from a system-design parent row."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT outline FROM videos WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        if not row or row["outline"] is None:
            return None
        return (
            json.loads(row["outline"]) if isinstance(row["outline"], str)
            else row["outline"]
        )


async def get_youtube_state(parent_id: str) -> dict | None:
    """Read YouTube publishing state for a parent video — used by the
    detail-page polling endpoint and by the publish-task handler's
    idempotency check.

    `youtube_metadata` is decoded eagerly: asyncpg returns JSONB as a
    string by default (no codec is registered for this pool), so callers
    would otherwise have to json.loads it themselves and forget."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, topic, final_video_url, hook_video_url,
                   youtube_status, youtube_video_id, youtube_url,
                   youtube_thumbnail_url, youtube_error,
                   youtube_published_at, youtube_metadata
            FROM videos
            WHERE id = $1 AND parent_id IS NULL;
            """,
            parent_id,
        )
        if not row:
            return None
        result = dict(row)
        meta = result.get("youtube_metadata")
        if isinstance(meta, str):
            try:
                result["youtube_metadata"] = json.loads(meta)
            except (json.JSONDecodeError, TypeError):
                result["youtube_metadata"] = None
        return result


async def set_youtube_assets(
    parent_id: str, metadata: dict, thumbnail_url: str,
) -> None:
    """Persist generated YouTube metadata + thumbnail URL on the parent row.

    Called by the /prepare-youtube endpoint (and by the publish-task handler
    when it has to generate assets on the fly because the user clicked
    publish without preparing first). Never touches `youtube_status` — the
    state machine for "prepared vs not prepared" is implicit in whether
    these two columns are populated.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE videos
            SET youtube_metadata = $2::jsonb,
                youtube_thumbnail_url = $3
            WHERE id = $1 AND parent_id IS NULL;
            """,
            parent_id, json.dumps(metadata), thumbnail_url,
        )


async def claim_youtube_publish_slot(parent_id: str) -> bool:
    """Atomically transition youtube_status -> 'pending' iff the row is in a
    publishable state. Returns True if we now own the slot, False if another
    publish is already in flight or the video is already published.

    Allowed source states: NULL, 'failed' (retry).
    """
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE videos
            SET youtube_status = 'pending', youtube_error = NULL
            WHERE id = $1 AND parent_id IS NULL
              AND final_video_url IS NOT NULL
              AND (youtube_status IS NULL OR youtube_status = 'failed');
            """,
            parent_id,
        )
        return result == "UPDATE 1"


async def claim_youtube_uploading(parent_id: str) -> bool:
    """Transition 'pending' -> 'uploading'. Returns True iff this caller owns
    the upload (locks out concurrent task dispatch). Idempotency primitive
    inside the publish-task handler."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE videos
            SET youtube_status = 'uploading'
            WHERE id = $1 AND parent_id IS NULL
              AND youtube_status = 'pending';
            """,
            parent_id,
        )
        return result == "UPDATE 1"


async def mark_youtube_published(
    parent_id: str,
    youtube_video_id: str,
    youtube_url: str,
    metadata: dict,
) -> None:
    """Terminal success update. Stores the YouTube URLs + the AI-generated
    title / description / tags / chapters JSON for later display.

    Does NOT overwrite `youtube_thumbnail_url` — that column already points
    at the GCS-hosted PNG we generated during prepare (or up-front during
    this same publish if the user skipped prepare). Keeping the GCS URL
    means the UI can keep displaying / offering download of the source
    PNG even after publish, instead of switching to the YouTube-CDN
    re-encode."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE videos
            SET youtube_status = 'published',
                youtube_video_id = $2,
                youtube_url = $3,
                youtube_metadata = $4::jsonb,
                youtube_error = NULL,
                youtube_published_at = now()
            WHERE id = $1 AND parent_id IS NULL;
            """,
            parent_id, youtube_video_id, youtube_url,
            json.dumps(metadata),
        )


async def mark_youtube_failed(parent_id: str, error: str) -> None:
    """Terminal failure update. Leaves the previously published URL alone if
    one exists (so a failed retry doesn't overwrite a successful upload)."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE videos
            SET youtube_status = 'failed',
                youtube_error = $2
            WHERE id = $1 AND parent_id IS NULL
              AND youtube_status IN ('pending', 'uploading');
            """,
            parent_id, error[:2000],
        )


async def reset_subtopic_for_retry(parent_id: str, index: int) -> None:
    """Flip a failed chapter row back to a fresh-pending state so the
    re-enqueued task can re-run the pipeline on it. Clears stage / message /
    error / status to their initial values; leaves manim_code / audio_script
    intact (they may be NULL for a chapter that never produced a video,
    or stale from a partial render — neither matters since the fresh pipeline
    overwrites them)."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET status = 'processing', stage = 'pending', "
            "       message = 'Waiting...', error = NULL, video_url = NULL "
            "WHERE parent_id = $1 AND subtopic_index = $2;",
            parent_id, index,
        )


async def reopen_parent_for_retry(parent_id: str) -> None:
    """Flip a system-design parent back to processing/generating so
    finalize_if_all_done's status guard fires again when the retried chapter
    settles, and so the WebSocket re-opens for the user. Clears the stitched
    video so the FinalVideoCard reverts to 'generating'."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET status = 'processing', stage = 'generating', "
            "       message = 'Retrying failed chapter...', "
            "       error = NULL, final_video_url = NULL "
            "WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )


async def has_outline(parent_id: str) -> bool:
    """Quick existence check used by the user-driven compose endpoint to
    decide whether to synthesize+persist a minimal outline (lecture mode)
    before YouTube assets are generated."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT outline IS NOT NULL AS has FROM videos "
            "WHERE id = $1 AND parent_id IS NULL;",
            parent_id,
        )
        return bool(row and row["has"])


async def set_final_video_url(parent_id: str, final_video_url: str) -> None:
    """Persist the stitched MP4 url on the parent row."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET final_video_url = $1 "
            "WHERE id = $2 AND parent_id IS NULL;",
            final_video_url, parent_id,
        )


async def get_chapter_artifacts(parent_id: str, index: int) -> dict | None:
    """Read the rendered artifacts (code + narration + section context)
    for one chapter — used by the editor flow to revise an existing render
    without re-running the scriptwriter from scratch."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, parent_id, subtopic_index, subtopic_title,
                   section_kind, manim_code, audio_script, video_url,
                   COALESCE(revision, 0) AS revision, status
            FROM videos
            WHERE parent_id = $1 AND subtopic_index = $2;
            """,
            parent_id, index,
        )
        return dict(row) if row else None


async def update_subtopic_record(subtopic_id: str, video_url: str) -> None:
    """Mark a subtopic video as completed with its URL."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET video_url = $1, status = 'completed' WHERE id = $2;",
            video_url, subtopic_id,
        )


async def mark_subtopic_failed(subtopic_id: str, error: str) -> None:
    """Mark a subtopic video as failed."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET status = 'failed', error = $1 WHERE id = $2;",
            error[:2000], subtopic_id,
        )


async def complete_parent_session(parent_id: str) -> None:
    """Set parent status based on children: completed if any succeeded, else failed."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'completed') AS ok,
                COUNT(*) FILTER (WHERE status = 'failed') AS fail
            FROM videos WHERE parent_id = $1;
            """,
            parent_id,
        )
        new_status = "completed" if row["ok"] > 0 else "failed"
        await conn.execute(
            "UPDATE videos SET status = $1 WHERE id = $2;",
            new_status, parent_id,
        )


async def mark_failed(video_id: str, error: str) -> None:
    """Mark a video as failed with the error message.

    Also flips any 'processing' search_history rows pointing at this
    session to 'failed' so the user sees the attempt with its terminal
    state instead of a stuck "processing" entry.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET status = 'failed', error = $1, stage = 'failed' WHERE id = $2;",
            error[:2000], video_id,
        )
        await conn.execute(
            "UPDATE search_history SET status = 'failed' "
            "WHERE session_id = $1 AND status = 'processing';",
            video_id,
        )


async def update_session_stage(
    session_id: str, stage: str, message: str | None = None,
) -> None:
    """Update the parent session's stage (starting/researching/generating/completed/failed)."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE videos SET stage = $1, message = COALESCE($2, message) "
            "WHERE id = $3 AND parent_id IS NULL;",
            stage, message, session_id,
        )


async def update_subtopic_stage(
    parent_id: str, index: int,
    stage: str, message: str | None = None,
    video_url: str | None = None, error: str | None = None,
) -> None:
    """Update a child subtopic row by (parent_id, index). Sets terminal `status`
    + `video_url` / `error` columns when stage is 'completed' or 'failed' so the
    existing semantic-cache and history queries keep working."""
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
    sql = (
        "UPDATE videos SET " + ", ".join(fields) +
        " WHERE parent_id = $1 AND subtopic_index = $2;"
    )
    async with pool.acquire() as conn:
        await conn.execute(sql, *params)


async def get_session_status(session_id: str) -> dict | None:
    """Return the WebSocket-shaped status payload for a session: parent stage +
    full ordered subtopic list. Replaces the in-memory `sessions` dict."""
    async with pool.acquire() as conn:
        parent = await conn.fetchrow(
            "SELECT id, topic, status, stage, message, error, "
            "       COALESCE(video_type, 'lecture') AS video_type, "
            "       final_video_url, "
            "       hook_video_url, hook_stage, hook_message "
            "FROM videos WHERE id = $1 AND parent_id IS NULL;",
            session_id,
        )
        if not parent:
            return None
        children = await conn.fetch(
            "SELECT subtopic_index, subtopic_title, stage, message, "
            "       video_url, status, error, section_kind "
            "FROM videos WHERE parent_id = $1 ORDER BY subtopic_index;",
            session_id,
        )

        if parent["status"] in ("completed", "failed"):
            stage = parent["status"]
        else:
            stage = parent["stage"] or "starting"

        return {
            "stage": stage,
            "topic": parent["topic"],
            "error": parent["error"],
            "video_type": parent["video_type"],
            "final_video_url": parent["final_video_url"],
            "hook_video_url": parent["hook_video_url"],
            "hook_stage": parent["hook_stage"],
            "hook_message": parent["hook_message"],
            "subtopics": [
                {
                    "index": c["subtopic_index"],
                    "subtopic_title": c["subtopic_title"],
                    "stage": c["stage"] or "pending",
                    "message": c["message"] or "Waiting...",
                    "video_url": c["video_url"],
                    "error": c["error"],
                    "section_kind": c["section_kind"],
                }
                for c in children
            ],
        }


async def find_active_session_by_topic(
    topic: str, video_type: str = "lecture",
) -> str | None:
    """Look up any in-flight parent session whose topic matches (case-insensitive).
    Used to dedupe duplicate generations for the same topic across users. Filtered
    by `video_type` so a system-design and a lecture for the same title can run
    concurrently without one stealing the other's session id."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id FROM videos "
            "WHERE parent_id IS NULL "
            "  AND status = 'processing' "
            "  AND COALESCE(video_type, 'lecture') = $2 "
            "  AND LOWER(topic) = LOWER($1) "
            "ORDER BY created_at DESC LIMIT 1;",
            topic.strip(), video_type,
        )
        return row["id"] if row else None


async def get_all_videos() -> list[dict]:
    """Return all completed parent videos with their subtopic children, newest first."""
    async with pool.acquire() as conn:
        parents = await conn.fetch(
            """
            SELECT id, topic, video_url, status, created_at
            FROM videos
            WHERE parent_id IS NULL AND status = 'completed'
            ORDER BY created_at DESC
            LIMIT 50;
            """,
        )
        results = []
        for p in parents:
            children = await conn.fetch(
                """
                SELECT subtopic_title, video_url, subtopic_index
                FROM videos
                WHERE parent_id = $1 AND status = 'completed' AND video_url IS NOT NULL
                ORDER BY subtopic_index;
                """,
                p["id"],
            )
            if children:
                results.append({
                    "id": p["id"],
                    "topic": p["topic"],
                    "created_at": p["created_at"],
                    "videos": [dict(c) for c in children],
                })
            elif p.get("video_url"):
                results.append({
                    "id": p["id"],
                    "topic": p["topic"],
                    "created_at": p["created_at"],
                    "videos": [{
                        "subtopic_title": p["topic"],
                        "video_url": p["video_url"],
                        "subtopic_index": 0,
                    }],
                })
        return results


# ---------------------------------------------------------------------------
# User & Search History
# ---------------------------------------------------------------------------

async def upsert_google_user(
    user_id: str, google_id: str, name: str, email: str, avatar_url: str,
    is_admin: bool = False,
) -> dict:
    """Insert or update a user from Google OAuth. Returns the user dict.

    is_admin is re-synced on every login so changes to the ADMIN_EMAILS
    env var take effect on next login (no stale flags on existing rows).
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM users WHERE google_id = $1;", google_id,
        )
        if row:
            await conn.execute(
                "UPDATE users SET name = $1, avatar_url = $2, is_admin = $3 "
                "WHERE google_id = $4;",
                name, avatar_url, is_admin, google_id,
            )
            return {
                **dict(row), "name": name, "avatar_url": avatar_url,
                "is_admin": is_admin,
            }

        await conn.execute(
            """INSERT INTO users (id, google_id, name, email, avatar_url, is_admin)
               VALUES ($1, $2, $3, $4, $5, $6);""",
            user_id, google_id, name, email, avatar_url, is_admin,
        )
        return {
            "id": user_id, "google_id": google_id,
            "name": name, "email": email, "avatar_url": avatar_url,
            "is_admin": is_admin,
        }


async def add_search_history(
    history_id: str, user_id: str, topic: str,
    session_id: str | None = None, status: str = "completed",
) -> None:
    """Insert or update a history row for one (user, session) pair.

    Eager submission-time callers write status='processing' so the user
    immediately sees their attempt in history; the finalize path later
    UPSERTs the same row to 'completed' or 'failed'. Without a
    session_id (e.g. legacy callers) we fall back to a plain INSERT.

    The 'completed' state is sticky — once a history row is completed
    we don't let a stray later call demote it back to 'processing'.
    """
    async with pool.acquire() as conn:
        if session_id:
            await conn.execute(
                """INSERT INTO search_history (id, user_id, topic, session_id, status)
                   VALUES ($1, $2, $3, $4, $5)
                   ON CONFLICT (user_id, session_id)
                   WHERE session_id IS NOT NULL
                   DO UPDATE SET
                     status = CASE
                       WHEN search_history.status = 'completed' THEN 'completed'
                       ELSE EXCLUDED.status
                     END,
                     topic = EXCLUDED.topic;""",
                history_id, user_id, topic, session_id, status,
            )
            return
        await conn.execute(
            """INSERT INTO search_history (id, user_id, topic, session_id, status)
               VALUES ($1, $2, $3, $4, $5);""",
            history_id, user_id, topic, session_id, status,
        )


async def reconcile_stale_history() -> None:
    """On startup, fix search_history rows stuck as 'processing'.

    If the linked video session finished (completed/failed), sync the status.
    If the session is still 'processing' (pipeline was interrupted), mark as failed.
    """
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE search_history sh
            SET status = v.status
            FROM videos v
            WHERE sh.session_id = v.id
              AND v.parent_id IS NULL
              AND sh.status = 'processing'
              AND v.status IN ('completed', 'failed');
        """)
        await conn.execute("""
            UPDATE search_history
            SET status = 'failed'
            WHERE status = 'processing'
              AND created_at < now() - interval '10 minutes';
        """)


async def get_user_history(user_id: str, limit: int = 50) -> list[dict]:
    """Return history entries for a user with attached video data.

    Includes in-flight ('processing') and terminal ('completed' /
    'failed') rows so the user sees every generation attempt — useful
    for spotting stuck or failed runs and re-trying them. The eager
    submission-time write is the reason 'processing' rows show up.
    """
    async with pool.acquire() as conn:
        # Reconcile any stale processing entries for this user against
        # the authoritative videos.status, so a row that finalized
        # without going through the explicit history-update path still
        # gets the right state on read.
        await conn.execute("""
            UPDATE search_history sh
            SET status = v.status
            FROM videos v
            WHERE sh.session_id = v.id
              AND v.parent_id IS NULL
              AND sh.user_id = $1
              AND sh.status = 'processing'
              AND v.status IN ('completed', 'failed');
        """, user_id)

        rows = await conn.fetch(
            """SELECT sh.id, sh.topic, sh.session_id, sh.status, sh.created_at,
                      v.id AS video_id,
                      COALESCE(v.video_type, 'lecture') AS video_type
               FROM search_history sh
               LEFT JOIN videos v ON v.id = sh.session_id AND v.parent_id IS NULL
               WHERE sh.user_id = $1
                 AND sh.status IN ('completed', 'processing', 'failed')
               ORDER BY sh.created_at DESC
               LIMIT $2;""",
            user_id, limit,
        )

        results = []
        for r in rows:
            entry = dict(r)
            if r["session_id"]:
                children = await conn.fetch(
                    """SELECT subtopic_title, video_url, subtopic_index
                       FROM videos
                       WHERE parent_id = $1 AND status = 'completed' AND video_url IS NOT NULL
                       ORDER BY subtopic_index;""",
                    r["session_id"],
                )
                entry["videos"] = [dict(c) for c in children]
            else:
                entry["videos"] = []
            results.append(entry)
        return results


async def delete_search_history(history_id: str, user_id: str) -> bool:
    """Delete a history entry. Returns True if deleted."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM search_history WHERE id = $1 AND user_id = $2;",
            history_id, user_id,
        )
        return result == "DELETE 1"


async def clear_user_history(user_id: str) -> None:
    """Delete all history entries for a user."""
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM search_history WHERE user_id = $1;", user_id,
        )


# ---------------------------------------------------------------------------
# Learning paths
# ---------------------------------------------------------------------------

async def create_learning_path(
    path_id: str, user_id: str, title: str, topics: list[str],
    embedding: list[float] | None = None,
) -> dict:
    """Create a new learning path with the given ordered topics.

    Used for admin / unlimited callers. Non-admin callers must go through
    `claim_path_slot` instead so the lifetime quota is enforced atomically
    against concurrent submissions.
    """
    topics_data = [
        {"topic": t, "session_id": None, "completed": False}
        for t in topics
    ]
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO learning_paths
               (id, user_id, title, topics, current_index, title_embedding)
               VALUES ($1, $2, $3, $4::jsonb, 0, $5::vector);""",
            path_id, user_id, title, json.dumps(topics_data),
            str(embedding) if embedding is not None else None,
        )
    return {
        "id": path_id, "title": title, "topics": topics_data, "current_index": 0,
    }


async def claim_path_slot(
    user_id: str, limit: int,
    path_id: str, title: str, topics: list[str],
    embedding: list[float] | None = None,
) -> dict | None:
    """Atomic count+insert under a per-user row lock — see `claim_video_slot`
    for the rationale. Returns the created path dict, or None if the user
    has already hit their lifetime path cap.
    """
    topics_data = [
        {"topic": t, "session_id": None, "completed": False}
        for t in topics
    ]
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT 1 FROM users WHERE id = $1 FOR UPDATE;", user_id,
            )
            row = await conn.fetchrow(
                "SELECT COUNT(*) AS n FROM learning_paths WHERE user_id = $1;",
                user_id,
            )
            if int(row["n"]) >= limit:
                return None
            await conn.execute(
                """INSERT INTO learning_paths
                   (id, user_id, title, topics, current_index, title_embedding)
                   VALUES ($1, $2, $3, $4::jsonb, 0, $5::vector);""",
                path_id, user_id, title, json.dumps(topics_data),
                str(embedding) if embedding is not None else None,
            )
    return {
        "id": path_id, "title": title, "topics": topics_data, "current_index": 0,
    }


async def find_user_path_by_exact_title(
    user_id: str, title: str,
) -> str | None:
    """L0: case-insensitive exact-title dedupe. Zero LLM cost."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id FROM learning_paths "
            "WHERE user_id = $1 AND LOWER(title) = LOWER($2) "
            "ORDER BY created_at DESC LIMIT 1;",
            user_id, title,
        )
        return row["id"] if row else None


async def find_user_path_by_embedding(
    user_id: str, embedding: list[float],
) -> str | None:
    """L2: fuzzy per-user dedupe via pgvector cosine."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, title,
                   1 - (title_embedding <=> $2::vector) AS similarity
            FROM learning_paths
            WHERE user_id = $1 AND title_embedding IS NOT NULL
            ORDER BY title_embedding <=> $2::vector
            LIMIT 1;
            """,
            user_id, str(embedding),
        )
        if not row:
            return None
        logger.info(
            "Path dedupe (L2 fuzzy): user=%s best=%r sim=%.4f hit=%s",
            user_id, row["title"], float(row["similarity"]),
            row["similarity"] >= SIMILARITY_THRESHOLD,
        )
        return row["id"] if row["similarity"] >= SIMILARITY_THRESHOLD else None


async def check_path_outline_cache(embedding: list[float]) -> list[str] | None:
    """L3: cross-user syllabus cache. Returns the topic-titles list of the
    most-similar existing path (any user), or None if below threshold."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT topics, title,
                   1 - (title_embedding <=> $1::vector) AS similarity
            FROM learning_paths
            WHERE title_embedding IS NOT NULL
            ORDER BY title_embedding <=> $1::vector
            LIMIT 1;
            """,
            str(embedding),
        )
        if not row:
            return None
        logger.info(
            "Path syllabus cache (L3): best=%r sim=%.4f hit=%s",
            row["title"], float(row["similarity"]),
            row["similarity"] >= SIMILARITY_THRESHOLD,
        )
        if row["similarity"] < SIMILARITY_THRESHOLD:
            return None
        topics_data = (
            json.loads(row["topics"]) if isinstance(row["topics"], str) else row["topics"]
        )
        return [t["topic"] for t in topics_data if t.get("topic")]


async def count_user_fresh_videos(user_id: str) -> int:
    """Count fresh /api/generate sessions created by this user (lifetime).

    Drives the educational-mode quota. Cached/in-flight hits leave
    `created_by_user_id` NULL so they're excluded automatically.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT COUNT(*) AS n FROM videos
               WHERE created_by_user_id = $1
                 AND parent_id IS NULL;""",
            user_id,
        )
        return int(row["n"]) if row else 0


async def count_user_paths(user_id: str) -> int:
    """Count learning paths created by this user (lifetime).

    Drives the path quota. Each `learning_paths` row is one path the
    user explicitly created — L0/L2 dedupe in /api/paths returns the
    existing row instead of inserting a new one, so dupes don't inflate.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COUNT(*) AS n FROM learning_paths WHERE user_id = $1;",
            user_id,
        )
        return int(row["n"]) if row else 0


async def get_user_paths(user_id: str) -> list[dict]:
    """Return all learning paths for the user, newest first."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT id, title, topics, current_index, created_at
               FROM learning_paths
               WHERE user_id = $1
               ORDER BY created_at DESC;""",
            user_id,
        )
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "topics": json.loads(r["topics"]) if isinstance(r["topics"], str) else r["topics"],
                "current_index": r["current_index"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]


async def get_learning_path(path_id: str, user_id: str) -> dict | None:
    """Return a single learning path with attached video data per topic."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT id, title, topics, current_index, created_at
               FROM learning_paths
               WHERE id = $1 AND user_id = $2;""",
            path_id, user_id,
        )
        if not row:
            return None

        topics = json.loads(row["topics"]) if isinstance(row["topics"], str) else row["topics"]

        # Attach video data for any topic that has a session_id.
        for t in topics:
            sid = t.get("session_id")
            if not sid:
                t["videos"] = []
                continue
            children = await conn.fetch(
                """SELECT subtopic_title, video_url, subtopic_index
                   FROM videos
                   WHERE parent_id = $1 AND status = 'completed' AND video_url IS NOT NULL
                   ORDER BY subtopic_index;""",
                sid,
            )
            t["videos"] = [dict(c) for c in children]

        return {
            "id": row["id"],
            "title": row["title"],
            "topics": topics,
            "current_index": row["current_index"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        }


async def attach_session_to_path_topic(
    path_id: str, user_id: str, index: int, session_id: str,
) -> bool:
    """Set the session_id for a topic at a given index. Returns True on success."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            """UPDATE learning_paths
               SET topics = jsonb_set(topics, ARRAY[$3::text, 'session_id'], to_jsonb($4::text))
               WHERE id = $1 AND user_id = $2;""",
            path_id, user_id, str(index), session_id,
        )
        return result == "UPDATE 1"


async def mark_path_topic_completed(
    path_id: str, user_id: str, index: int,
) -> dict | None:
    """Mark a topic as completed and advance current_index past consecutive done topics."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topics, current_index FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        if not row:
            return None
        topics = json.loads(row["topics"]) if isinstance(row["topics"], str) else row["topics"]
        if index < 0 or index >= len(topics):
            return None
        topics[index]["completed"] = True

        # Advance current_index past any consecutive completed topics from the start.
        new_current = row["current_index"]
        while new_current < len(topics) and topics[new_current].get("completed"):
            new_current += 1

        await conn.execute(
            """UPDATE learning_paths
               SET topics = $3::jsonb, current_index = $4
               WHERE id = $1 AND user_id = $2;""",
            path_id, user_id, json.dumps(topics), new_current,
        )
        return {"current_index": new_current, "topics": topics}


async def delete_learning_path(path_id: str, user_id: str) -> bool:
    """Delete a learning path. Returns True if deleted."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        return result == "DELETE 1"


async def append_path_topic(path_id: str, user_id: str, topic: str) -> dict | None:
    """Append a new topic to the end of a path. Returns updated topics list."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topics FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        if not row:
            return None
        topics = json.loads(row["topics"]) if isinstance(row["topics"], str) else row["topics"]
        topics.append({"topic": topic, "session_id": None, "completed": False})
        await conn.execute(
            """UPDATE learning_paths SET topics = $3::jsonb
               WHERE id = $1 AND user_id = $2;""",
            path_id, user_id, json.dumps(topics),
        )
        return {"topics": topics}


# ---------------------------------------------------------------------------
# Path-level YouTube publishing — mirrors the per-video YouTube state
# machine but keyed by learning_paths.id so a whole path can be stitched
# end-to-end and uploaded as a single video.
# ---------------------------------------------------------------------------

async def get_path_section_videos_in_order(
    path_id: str, user_id: str,
) -> list[dict] | None:
    """Return all completed children of every topic session in path order,
    flattened. Used by the path-level compose endpoint as the input to the
    renderer's /compose call.

    Returns None if the path doesn't exist for this user. Returns [] when
    no topics have any completed videos yet."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topics FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        if not row:
            return None
        topics = json.loads(row["topics"]) if isinstance(row["topics"], str) else row["topics"]

        all_sections: list[dict] = []
        global_index = 0
        for topic_idx, t in enumerate(topics):
            sid = t.get("session_id")
            if not sid:
                continue
            children = await conn.fetch(
                """SELECT subtopic_title, video_url, subtopic_index, section_kind
                   FROM videos
                   WHERE parent_id = $1 AND status = 'completed'
                     AND video_url IS NOT NULL
                   ORDER BY subtopic_index;""",
                sid,
            )
            for c in children:
                all_sections.append({
                    "subtopic_index": global_index,
                    "subtopic_title": c["subtopic_title"],
                    "section_kind": c["section_kind"],
                    "video_url": c["video_url"],
                    "topic_index": topic_idx,
                    "topic_title": t.get("topic", ""),
                })
                global_index += 1
        return all_sections


async def get_first_topic_hook_url(
    path_id: str, user_id: str,
) -> str | None:
    """Return the hook_video_url of the FIRST topic in this path that has
    one. Used by the path-level compose endpoint to prepend a single hook
    on the stitched MP4 — we only want one opener per path, not one per
    topic."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT topics FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        if not row:
            return None
        topics = (
            json.loads(row["topics"])
            if isinstance(row["topics"], str) else row["topics"]
        )
        for t in topics:
            sid = t.get("session_id")
            if not sid:
                continue
            hook = await conn.fetchval(
                "SELECT hook_video_url FROM videos "
                "WHERE id = $1 AND parent_id IS NULL;",
                sid,
            )
            if hook:
                return hook
        return None


async def get_path_youtube_state(
    path_id: str, user_id: str,
) -> dict | None:
    """Read the path-level YouTube publishing state. Decodes the JSONB
    `youtube_metadata` eagerly so callers don't have to."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, title, final_video_url,
                   youtube_status, youtube_video_id, youtube_url,
                   youtube_error, youtube_published_at, youtube_metadata
            FROM learning_paths
            WHERE id = $1 AND user_id = $2;
            """,
            path_id, user_id,
        )
        if not row:
            return None
        result = dict(row)
        meta = result.get("youtube_metadata")
        if isinstance(meta, str):
            try:
                result["youtube_metadata"] = json.loads(meta)
            except (json.JSONDecodeError, TypeError):
                result["youtube_metadata"] = None
        return result


async def get_path_outline(path_id: str, user_id: str) -> dict | None:
    """Read the persisted YouTube outline for a path."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT outline FROM learning_paths WHERE id = $1 AND user_id = $2;",
            path_id, user_id,
        )
        if not row or row["outline"] is None:
            return None
        return (
            json.loads(row["outline"]) if isinstance(row["outline"], str)
            else row["outline"]
        )


async def set_path_outline(
    path_id: str, user_id: str, outline: dict,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE learning_paths SET outline = $3::jsonb "
            "WHERE id = $1 AND user_id = $2;",
            path_id, user_id, json.dumps(outline),
        )


async def set_path_final_video_url(
    path_id: str, user_id: str, final_video_url: str,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE learning_paths SET final_video_url = $3 "
            "WHERE id = $1 AND user_id = $2;",
            path_id, user_id, final_video_url,
        )


async def set_path_youtube_assets(
    path_id: str, user_id: str, metadata: dict,
) -> None:
    """Persist generated YouTube metadata on a path row. Thumbnail
    generation is currently disabled, so no thumbnail column is touched."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE learning_paths
            SET youtube_metadata = $3::jsonb
            WHERE id = $1 AND user_id = $2;
            """,
            path_id, user_id, json.dumps(metadata),
        )


async def claim_path_youtube_publish_slot(
    path_id: str, user_id: str, force: bool = False,
) -> bool:
    """Atomically transition a path's youtube_status -> 'pending'.

    Default mode (`force=False`) only claims from NULL or 'failed' — the
    standard publish-or-retry-failed flow.

    `force=True` allows claiming from 'published' too, AND clears the
    previously-published video_id/url/timestamp so the next publish writes
    a fresh row to YouTube. Still refuses to overwrite an in-flight
    publish ('pending'/'uploading') — those have a real upload happening
    that the caller shouldn't trample.
    """
    if force:
        sql = """
            UPDATE learning_paths
            SET youtube_status = 'pending',
                youtube_error = NULL,
                youtube_video_id = NULL,
                youtube_url = NULL,
                youtube_published_at = NULL
            WHERE id = $1 AND user_id = $2
              AND final_video_url IS NOT NULL
              AND (youtube_status IS NULL
                   OR youtube_status = 'failed'
                   OR youtube_status = 'published');
        """
    else:
        sql = """
            UPDATE learning_paths
            SET youtube_status = 'pending', youtube_error = NULL
            WHERE id = $1 AND user_id = $2
              AND final_video_url IS NOT NULL
              AND (youtube_status IS NULL OR youtube_status = 'failed');
        """
    async with pool.acquire() as conn:
        result = await conn.execute(sql, path_id, user_id)
        return result == "UPDATE 1"


async def claim_path_youtube_uploading(path_id: str) -> bool:
    """Transition path's 'pending' -> 'uploading'. Used by the publish-task
    handler — keyed only by path_id since Cloud Tasks dispatch carries no
    user context."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            """
            UPDATE learning_paths
            SET youtube_status = 'uploading'
            WHERE id = $1 AND youtube_status = 'pending';
            """,
            path_id,
        )
        return result == "UPDATE 1"


async def get_path_youtube_state_by_id(path_id: str) -> dict | None:
    """User-agnostic state read for the publish-task handler."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, user_id, title, final_video_url, outline,
                   youtube_status, youtube_metadata
            FROM learning_paths
            WHERE id = $1;
            """,
            path_id,
        )
        if not row:
            return None
        result = dict(row)
        for col in ("youtube_metadata", "outline"):
            v = result.get(col)
            if isinstance(v, str):
                try:
                    result[col] = json.loads(v)
                except (json.JSONDecodeError, TypeError):
                    result[col] = None
        return result


async def mark_path_youtube_published(
    path_id: str,
    youtube_video_id: str,
    youtube_url: str,
    metadata: dict,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE learning_paths
            SET youtube_status = 'published',
                youtube_video_id = $2,
                youtube_url = $3,
                youtube_metadata = $4::jsonb,
                youtube_error = NULL,
                youtube_published_at = now()
            WHERE id = $1;
            """,
            path_id, youtube_video_id, youtube_url, json.dumps(metadata),
        )


async def mark_path_youtube_failed(path_id: str, error: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE learning_paths
            SET youtube_status = 'failed', youtube_error = $2
            WHERE id = $1 AND youtube_status IN ('pending', 'uploading');
            """,
            path_id, error[:2000],
        )


# ---------------------------------------------------------------------------
# Quizzes
# ---------------------------------------------------------------------------

async def get_session_topic_and_subtopics(session_id: str) -> dict | None:
    """Return {topic, subtopics: [str]} for a video session — used as
    quiz-generation context. None if session not found."""
    async with pool.acquire() as conn:
        parent = await conn.fetchrow(
            "SELECT topic FROM videos WHERE id = $1 AND parent_id IS NULL;",
            session_id,
        )
        if not parent:
            return None
        children = await conn.fetch(
            "SELECT subtopic_title FROM videos "
            "WHERE parent_id = $1 AND status = 'completed' "
            "ORDER BY subtopic_index;",
            session_id,
        )
        return {
            "topic": parent["topic"],
            "subtopics": [c["subtopic_title"] for c in children if c["subtopic_title"]],
        }


async def get_quiz(session_id: str) -> list[dict] | None:
    """Return the cached quiz (full questions including answers) or None."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT questions FROM quizzes WHERE session_id = $1;",
            session_id,
        )
        if not row:
            return None
        return (
            json.loads(row["questions"]) if isinstance(row["questions"], str) else row["questions"]
        )


async def save_quiz(session_id: str, questions: list[dict]) -> None:
    """Persist a generated quiz. Idempotent via ON CONFLICT."""
    async with pool.acquire() as conn:
        await conn.execute(
            """INSERT INTO quizzes (session_id, questions)
               VALUES ($1, $2::jsonb)
               ON CONFLICT (session_id) DO UPDATE
                 SET questions = EXCLUDED.questions;""",
            session_id, json.dumps(questions),
        )


# ---------------------------------------------------------------------------
# Waitlist
# ---------------------------------------------------------------------------

WAITLIST_SOURCES = {"educational_quota", "path_quota", "manual"}
WAITLIST_STATUSES = {"pending", "contacted", "granted", "declined"}


async def upsert_waitlist_entry(
    user_id: str, email: str, source: str, note: str | None,
) -> dict:
    """Insert or update this user's waitlist row. Latest source/note wins.
    Returns the persisted row."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO waitlist (id, user_id, email, source, note)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (user_id) DO UPDATE
              SET source = EXCLUDED.source,
                  note   = COALESCE(EXCLUDED.note, waitlist.note),
                  email  = EXCLUDED.email
            RETURNING id, user_id, email, source, note, status, created_at, contacted_at;
            """,
            str(uuid.uuid4()), user_id, email, source, note,
        )
        return dict(row)


async def get_waitlist_entry_for_user(user_id: str) -> dict | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, user_id, email, source, note, status, created_at, contacted_at
            FROM waitlist WHERE user_id = $1;
            """,
            user_id,
        )
        return dict(row) if row else None


async def list_waitlist_entries(
    status_filter: str | None = None, limit: int = 200,
) -> list[dict]:
    """Admin viewer feed. Joins users for name/avatar. Newest first."""
    async with pool.acquire() as conn:
        if status_filter:
            rows = await conn.fetch(
                """
                SELECT w.id, w.user_id, w.email, w.source, w.note, w.status,
                       w.created_at, w.contacted_at,
                       u.name, u.avatar_url
                FROM waitlist w
                LEFT JOIN users u ON u.id = w.user_id
                WHERE w.status = $1
                ORDER BY w.created_at DESC
                LIMIT $2;
                """,
                status_filter, limit,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT w.id, w.user_id, w.email, w.source, w.note, w.status,
                       w.created_at, w.contacted_at,
                       u.name, u.avatar_url
                FROM waitlist w
                LEFT JOIN users u ON u.id = w.user_id
                ORDER BY w.created_at DESC
                LIMIT $1;
                """,
                limit,
            )
        return [dict(r) for r in rows]


async def update_waitlist_status(entry_id: str, status: str) -> dict | None:
    """Admin sets status. Stamps contacted_at when moving to non-pending."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE waitlist
            SET status = $2,
                contacted_at = CASE
                    WHEN $2 = 'pending' THEN NULL
                    WHEN waitlist.contacted_at IS NULL THEN now()
                    ELSE waitlist.contacted_at
                END
            WHERE id = $1
            RETURNING id, user_id, email, source, note, status, created_at, contacted_at;
            """,
            entry_id, status,
        )
        return dict(row) if row else None
