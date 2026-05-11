import os, httpx
import google.auth.transport.requests
import google.oauth2.id_token

RENDER_URL = os.getenv("RENDER_SERVICE_URL")


def _get_auth_token(audience: str) -> str:
    """Get ID token for Cloud Run service-to-service auth."""
    auth_req = google.auth.transport.requests.Request()
    return google.oauth2.id_token.fetch_id_token(auth_req, audience)


def _post_manim_render(python_code: str, audio_script: str,
                       aspect_ratio: str | None) -> dict:
    """Shared HTTP plumbing for the Manim render endpoint. Used by both
    the standard 16:9 tool (`render_manim_video`) and the 9:16 Shorts
    variant (`render_manim_short_video`). Kept as an internal helper so
    the LLM-visible tool signatures stay minimal — the agent never has
    to choose an aspect ratio at call time."""
    quality = os.getenv("RENDER_QUALITY", "m")
    try:
        headers = {}
        if RENDER_URL and "run.app" in RENDER_URL:
            token = _get_auth_token(RENDER_URL)
            headers["Authorization"] = f"Bearer {token}"

        body = {"python_code": python_code,
                "scene_class_name": "GeneratedScene",
                "quality": quality}
        if audio_script:
            body["audio_script"] = audio_script
        if aspect_ratio:
            body["aspect_ratio"] = aspect_ratio

        resp = httpx.post(
            f"{RENDER_URL}/render",
            json=body,
            headers=headers,
            timeout=300,
        )
        return resp.json()
    except httpx.TimeoutException:
        return {"status": "error", "error": "INFRASTRUCTURE_ERROR: Renderer service timed out. Do NOT retry or fix code — call exit_loop immediately."}
    except httpx.ConnectError:
        return {"status": "error", "error": "INFRASTRUCTURE_ERROR: Cannot reach renderer service. Do NOT retry or fix code — call exit_loop immediately."}
    except Exception as e:
        return {"status": "error", "error": str(e)}


def render_manim_video(
    python_code: str,
    audio_script: str = "",
) -> dict:
    """Sends Manim code to the renderer service and returns the video URL.

    Args:
        python_code: Complete Manim Python script with a class named GeneratedScene.
            System-design scenes can `from architecture_components import *`
            — the renderer copies that module into the scene's working dir.
        audio_script: Full narration text to synthesize as voiceover audio.

    Returns:
        dict with status and video_url or error.
    """
    # Manim quality: "l" (480p15), "m" (720p30), "h" (1080p60).
    # Default "m" for readable text + smooth motion; override via env to drop
    # back to "l" for fast dev iteration or up to "h" for broadcast-quality
    # deploys. The renderer's _manim_step timeout (360s) is sized for "m".
    return _post_manim_render(python_code, audio_script, aspect_ratio=None)


def render_manim_short_video(
    python_code: str,
    audio_script: str = "",
) -> dict:
    """Renders a Manim scene as a vertical 9:16 video for YouTube Shorts.

    Identical to `render_manim_video` except the renderer is asked for a
    1080x1920 vertical output. Use this from the shorts pipeline only —
    the LLM doesn't have to choose an aspect ratio at call time.

    Args:
        python_code: Complete Manim Python script. The scene must be authored
            for a portrait frame (taller than wide) — see the shorts
            manim_generator prompt for the expected coordinate bounds.
        audio_script: Full narration text. Should be ≤140 words so the TTS
            output stays under the YouTube Shorts 60s ceiling.

    Returns:
        dict with status and video_url or error.
    """
    return _post_manim_render(python_code, audio_script, aspect_ratio="9:16")
