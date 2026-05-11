"""Cloud Tasks enqueue helper for subtopic processing.

Three modes resolved at startup from env vars:

- Production: SUBTOPIC_QUEUE set, CLOUD_TASKS_EMULATOR_HOST unset
  -> google-cloud-tasks SDK targets real Cloud Tasks, OIDC auth attached.
- Local dev: SUBTOPIC_QUEUE set, CLOUD_TASKS_EMULATOR_HOST set
  -> SDK transparently targets the emulator (the env var is honored by the SDK
  itself, no code branching needed). OIDC headers omitted.
- Direct fallback: SUBTOPIC_QUEUE unset
  -> Plain httpx POST to the agents service. Bypasses the queue entirely; only
  for single-service debugging outside docker-compose.
"""
from __future__ import annotations

import json
import logging
import os

import httpx

logger = logging.getLogger(__name__)

PROJECT_ID = os.getenv("GCP_PROJECT_ID") or os.getenv("GOOGLE_CLOUD_PROJECT", "")
LOCATION = os.getenv("CLOUD_TASKS_LOCATION", "")
QUEUE = os.getenv("SUBTOPIC_QUEUE", "")
# Separate queue for YouTube uploads — uploads can take minutes and we don't
# want them starving the subtopic worker pool. Falls back to QUEUE if unset.
YOUTUBE_QUEUE = os.getenv("YOUTUBE_QUEUE", "") or QUEUE
OIDC_SA = os.getenv("OIDC_SERVICE_ACCOUNT_EMAIL", "")
EMULATOR_HOST = os.getenv("CLOUD_TASKS_EMULATOR_HOST", "")

AGENTS_URL = os.getenv("AGENTS_SERVICE_URL", "")
# YouTube publish tasks target the API itself (the metadata/publisher modules
# live in this service). In Cloud Run set this to the API's public URL so
# Cloud Tasks can dispatch and OIDC-validate the call.
API_PUBLIC_URL = os.getenv("API_PUBLIC_URL", "")


def _queue_enabled() -> bool:
    return bool(QUEUE and PROJECT_ID and LOCATION and AGENTS_URL)


_client = None


def _get_client():
    """Lazy-init the Cloud Tasks client. Imported lazily so the package is
    optional in test environments that go through the direct-HTTP fallback.

    Unlike Pub/Sub / Firestore, the Cloud Tasks SDK does NOT honor an
    `*_EMULATOR_HOST` env var on its own. When EMULATOR_HOST is set we have to
    build the client with an explicit insecure gRPC channel pointing at the
    emulator; otherwise the SDK tries to authenticate against the real GCP
    Tasks API and fails with `Permission denied on resource project ...`.
    """
    global _client
    if _client is None:
        from google.cloud import tasks_v2  # type: ignore
        if EMULATOR_HOST:
            import grpc
            from google.cloud.tasks_v2.services.cloud_tasks.transports import (
                CloudTasksGrpcTransport,
            )
            channel = grpc.insecure_channel(EMULATOR_HOST)
            transport = CloudTasksGrpcTransport(channel=channel)
            _client = tasks_v2.CloudTasksClient(transport=transport)
            logger.info("[cloud_tasks] using emulator at %s", EMULATOR_HOST)
        else:
            _client = tasks_v2.CloudTasksClient()
    return _client


async def enqueue_subtopic_task(
    video_id: str, subtopic_data: dict, index: int,
) -> None:
    """Enqueue one subtopic for processing. Returns immediately after enqueue."""
    payload = {
        "video_id": video_id,
        "subtopic_data": subtopic_data,
        "index": index,
    }

    if not _queue_enabled():
        logger.info(
            "[cloud_tasks] queue disabled, falling back to direct HTTP "
            "(video_id=%s, index=%d)", video_id, index,
        )
        await _direct_post(payload)
        return

    from google.cloud import tasks_v2  # type: ignore

    client = _get_client()
    parent = client.queue_path(PROJECT_ID, LOCATION, QUEUE)
    target = f"{AGENTS_URL}/process-subtopic-task"

    http_request = {
        "http_method": tasks_v2.HttpMethod.POST,
        "url": target,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload).encode(),
    }

    if OIDC_SA and not EMULATOR_HOST:
        http_request["oidc_token"] = {
            "service_account_email": OIDC_SA,
            "audience": AGENTS_URL,
        }

    task = {"http_request": http_request}

    logger.info(
        "[cloud_tasks] enqueue video_id=%s index=%d -> %s%s",
        video_id, index, target,
        " (emulator)" if EMULATOR_HOST else "",
    )

    try:
        client.create_task(request={"parent": parent, "task": task})
    except Exception as exc:
        logger.exception(
            "[cloud_tasks] enqueue failed video_id=%s index=%d: %s",
            video_id, index, exc,
        )
        raise


async def enqueue_youtube_publish_task(parent_id: str) -> None:
    """Enqueue a YouTube publish job for a completed system-design parent.

    Targets the API's own /youtube/publish-task handler (the metadata +
    uploader modules live in this service, not in agents). Uses
    YOUTUBE_QUEUE if set, otherwise falls back to the same queue as
    subtopic tasks. Falls through to direct HTTP if no queue is
    configured at all (single-service local debugging).
    """
    payload = {"parent_id": parent_id}

    target_base = API_PUBLIC_URL
    target_path = "/youtube/publish-task"

    if not target_base:
        # Refuse to dispatch — falling back to AGENTS_URL would route the
        # task to a service that has no /youtube/publish-task handler. Set
        # API_PUBLIC_URL to the API's own URL (docker-compose defaults to
        # http://api:8080).
        raise RuntimeError(
            "API_PUBLIC_URL is not configured — cannot enqueue YouTube "
            "publish task. Set API_PUBLIC_URL to this service's URL.",
        )

    queue_ok = bool(YOUTUBE_QUEUE and PROJECT_ID and LOCATION)

    if not queue_ok:
        logger.info(
            "[cloud_tasks] queue disabled, falling back to direct HTTP "
            "for youtube publish (parent_id=%s)", parent_id,
        )
        await _direct_post(
            payload,
            target_path=target_path,
            target_base=target_base,
        )
        return

    from google.cloud import tasks_v2  # type: ignore

    client = _get_client()
    parent = client.queue_path(PROJECT_ID, LOCATION, YOUTUBE_QUEUE)
    target = f"{target_base}{target_path}"

    http_request = {
        "http_method": tasks_v2.HttpMethod.POST,
        "url": target,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload).encode(),
    }

    if OIDC_SA and not EMULATOR_HOST:
        http_request["oidc_token"] = {
            "service_account_email": OIDC_SA,
            "audience": target_base,
        }

    task = {"http_request": http_request}

    logger.info(
        "[cloud_tasks] enqueue youtube publish parent_id=%s -> %s%s",
        parent_id, target,
        " (emulator)" if EMULATOR_HOST else "",
    )

    try:
        client.create_task(request={"parent": parent, "task": task})
    except Exception as exc:
        logger.exception(
            "[cloud_tasks] youtube publish enqueue failed parent_id=%s: %s",
            parent_id, exc,
        )
        raise


async def enqueue_path_youtube_publish_task(path_id: str) -> None:
    """Same wiring as `enqueue_youtube_publish_task` but for a learning
    path's stitched MP4. Targets `/youtube/path-publish-task`."""
    payload = {"path_id": path_id}

    target_base = API_PUBLIC_URL
    target_path = "/youtube/path-publish-task"

    if not target_base:
        raise RuntimeError(
            "API_PUBLIC_URL is not configured — cannot enqueue path "
            "YouTube publish task. Set API_PUBLIC_URL to this service's URL.",
        )

    queue_ok = bool(YOUTUBE_QUEUE and PROJECT_ID and LOCATION)

    if not queue_ok:
        logger.info(
            "[cloud_tasks] queue disabled, falling back to direct HTTP "
            "for path youtube publish (path_id=%s)", path_id,
        )
        await _direct_post(
            payload,
            target_path=target_path,
            target_base=target_base,
        )
        return

    from google.cloud import tasks_v2  # type: ignore

    client = _get_client()
    parent = client.queue_path(PROJECT_ID, LOCATION, YOUTUBE_QUEUE)
    target = f"{target_base}{target_path}"

    http_request = {
        "http_method": tasks_v2.HttpMethod.POST,
        "url": target,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload).encode(),
    }

    if OIDC_SA and not EMULATOR_HOST:
        http_request["oidc_token"] = {
            "service_account_email": OIDC_SA,
            "audience": target_base,
        }

    task = {"http_request": http_request}

    logger.info(
        "[cloud_tasks] enqueue path youtube publish path_id=%s -> %s%s",
        path_id, target,
        " (emulator)" if EMULATOR_HOST else "",
    )

    try:
        client.create_task(request={"parent": parent, "task": task})
    except Exception as exc:
        logger.exception(
            "[cloud_tasks] path youtube publish enqueue failed path_id=%s: %s",
            path_id, exc,
        )
        raise


async def enqueue_hook_task(
    video_id: str, topic: str, mode: str,
    curriculum_summary: str | None = None,
) -> None:
    """Enqueue a hook-generation task. Runs in parallel with subtopic tasks
    (same queue) and writes hook_video_url back to the parent row when done.

    Best-effort: a hook failure must NEVER fail the parent video, so the
    handler returns 200 on internal exception (no retry) — see
    `services/agents/main.py:/generate-hook-task`.
    """
    payload = {
        "video_id": video_id,
        "topic": topic,
        "mode": mode,
        "curriculum_summary": curriculum_summary,
    }
    target_path = "/generate-hook-task"

    if not _queue_enabled():
        logger.info(
            "[cloud_tasks] queue disabled, falling back to direct HTTP "
            "for hook (video_id=%s mode=%s)", video_id, mode,
        )
        await _direct_post(payload, target_path=target_path)
        return

    from google.cloud import tasks_v2  # type: ignore

    client = _get_client()
    parent = client.queue_path(PROJECT_ID, LOCATION, QUEUE)
    target = f"{AGENTS_URL}{target_path}"

    http_request = {
        "http_method": tasks_v2.HttpMethod.POST,
        "url": target,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload).encode(),
    }

    if OIDC_SA and not EMULATOR_HOST:
        http_request["oidc_token"] = {
            "service_account_email": OIDC_SA,
            "audience": AGENTS_URL,
        }

    task = {"http_request": http_request}

    logger.info(
        "[cloud_tasks] enqueue hook video_id=%s mode=%s -> %s%s",
        video_id, mode, target,
        " (emulator)" if EMULATOR_HOST else "",
    )

    try:
        client.create_task(request={"parent": parent, "task": task})
    except Exception as exc:
        logger.exception(
            "[cloud_tasks] hook enqueue failed video_id=%s: %s",
            video_id, exc,
        )
        # Don't raise — hook is best-effort.


async def enqueue_revision_task(
    parent_id: str, index: int, feedback: str,
    subtopic_data: dict | None = None,
) -> None:
    """Enqueue a chapter-revision task. Same queue + auth wiring as
    enqueue_subtopic_task; the only difference is the target endpoint
    (/process-revision-task) and payload shape."""
    payload = {
        "parent_id": parent_id,
        "index": index,
        "feedback": feedback,
        "subtopic_data": subtopic_data or {},
    }

    target_path = "/process-revision-task"

    if not _queue_enabled():
        logger.info(
            "[cloud_tasks] queue disabled, falling back to direct HTTP "
            "(revision parent_id=%s index=%d)", parent_id, index,
        )
        await _direct_post(payload, target_path=target_path)
        return

    from google.cloud import tasks_v2  # type: ignore

    client = _get_client()
    parent = client.queue_path(PROJECT_ID, LOCATION, QUEUE)
    target = f"{AGENTS_URL}{target_path}"

    http_request = {
        "http_method": tasks_v2.HttpMethod.POST,
        "url": target,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload).encode(),
    }

    if OIDC_SA and not EMULATOR_HOST:
        http_request["oidc_token"] = {
            "service_account_email": OIDC_SA,
            "audience": AGENTS_URL,
        }

    task = {"http_request": http_request}

    logger.info(
        "[cloud_tasks] enqueue revision parent_id=%s index=%d -> %s%s",
        parent_id, index, target,
        " (emulator)" if EMULATOR_HOST else "",
    )

    try:
        client.create_task(request={"parent": parent, "task": task})
    except Exception as exc:
        logger.exception(
            "[cloud_tasks] revision enqueue failed parent_id=%s index=%d: %s",
            parent_id, index, exc,
        )
        raise


async def _direct_post(
    payload: dict,
    target_path: str = "/process-subtopic-task",
    target_base: str | None = None,
) -> None:
    """Fallback path: skip queue, POST straight to the target service.
    Fire-and-forget so the API doesn't block on the 3-9 minute pipeline.

    `target_base` defaults to AGENTS_URL (subtopic / revision tasks); the
    YouTube publish task overrides it to API_PUBLIC_URL (the handler lives
    in this service)."""
    import asyncio

    base = target_base or AGENTS_URL
    if not base:
        logger.error(
            "[cloud_tasks] direct fallback skipped: no target base "
            "(neither target_base nor AGENTS_URL is set)",
        )
        return

    async def _run():
        headers = {"Content-Type": "application/json"}
        if base and "run.app" in base:
            import google.auth.transport.requests
            import google.oauth2.id_token
            auth_req = google.auth.transport.requests.Request()
            tok = google.oauth2.id_token.fetch_id_token(auth_req, base)
            headers["Authorization"] = f"Bearer {tok}"
        timeouts = httpx.Timeout(connect=30, read=1800, write=30, pool=60)
        async with httpx.AsyncClient(timeout=timeouts, headers=headers) as client:
            try:
                resp = await client.post(
                    f"{base}{target_path}", json=payload,
                )
                if resp.status_code >= 500:
                    # Identify the payload — task shapes vary:
                    # subtopic has video_id, revisions / youtube parent has parent_id,
                    # path-level youtube has path_id.
                    ident = (
                        payload.get("video_id")
                        or payload.get("parent_id")
                        or payload.get("path_id")
                        or "?"
                    )
                    logger.error(
                        "[cloud_tasks] direct fallback got %d for %s index=%s",
                        resp.status_code, ident, payload.get("index"),
                    )
            except Exception as exc:
                logger.exception(
                    "[cloud_tasks] direct fallback failed: %s", exc,
                )

    asyncio.create_task(_run())
