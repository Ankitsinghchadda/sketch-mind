import os, subprocess, tempfile, uuid, time, logging, re, asyncio, shutil
from functools import partial
from urllib.parse import quote
from fastapi import FastAPI
from pydantic import BaseModel
import httpx
from google.cloud import storage
from google.cloud import texttospeech_v1beta1 as texttospeech


def _public_object_url(bucket: str, name: str) -> str:
    # Direct-download URL for a public GCS object. Hand-rolled (rather
    # than `blob.public_url`) so the URL is deterministic regardless of
    # SDK version or bucket access mode. Object public-read is granted
    # at the bucket level via the `allUsers -> roles/storage.objectViewer`
    # IAM binding in deploy.sh — no per-object ACLs needed.
    return f"https://storage.googleapis.com/{bucket}/{quote(name, safe='/~')}"


# Path to the architecture-component library that ships with this image.
# `_manim_step` copies it into each scene's working directory so generated
# Manim code can `from architecture_components import *`.
ARCH_COMPONENTS_SRC = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "architecture_components.py",
)

app = FastAPI(title="SketchMind Renderer")
GCS_BUCKET = os.getenv("GCS_BUCKET")
logger = logging.getLogger(__name__)

# ── TTS provider config ───────────────────────────────────────────────────
# ElevenLabs is the primary provider (more natural-sounding for long-form
# educational content). Google Cloud TTS (Journey voice) is the fallback
# when ELEVENLABS_API_KEY isn't set — keeps local dev / CI working without
# requiring the key, and gives us a graceful degrade path if ElevenLabs is
# down or rate-limited.
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "")
ELEVENLABS_VOICE_ID = os.getenv(
    "ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM",  # Rachel — warm, neutral
)
ELEVENLABS_MODEL_ID = os.getenv(
    "ELEVENLABS_MODEL_ID", "eleven_multilingual_v2",
)
# ElevenLabs gates higher-bitrate MP3 outputs behind paid tiers:
#   - Free / Starter: mp3_44100_128 (max)
#   - Creator+: mp3_44100_192
#   - Pro+: mp3_44100_320 / pcm_44100
# Default to 128 (works on every tier); override via env once you upgrade.
ELEVENLABS_OUTPUT_FORMAT = os.getenv(
    "ELEVENLABS_OUTPUT_FORMAT", "mp3_44100_128",
)

# Google Cloud TTS (v1beta1) — Gemini-TTS preview voices. The legacy
# Journey voice is still selectable by setting GOOGLE_TTS_MODEL="" and
# GOOGLE_TTS_VOICE="en-US-Journey-D", but the default is the new
# Callirrhoe voice with prompt-steered tone (preview model — naming and
# pricing can shift without notice; revisit before prod).
GOOGLE_TTS_MODEL = os.getenv(
    "GOOGLE_TTS_MODEL", "gemini-3.1-flash-tts-preview",
)
GOOGLE_TTS_VOICE = os.getenv("GOOGLE_TTS_VOICE", "Callirrhoe")
GOOGLE_TTS_LANG = os.getenv("GOOGLE_TTS_LANG", "en-US")
GOOGLE_TTS_PROMPT = os.getenv(
    "GOOGLE_TTS_PROMPT",
    "Read aloud in a warm, welcoming tone, like a patient teacher "
    "explaining the topic to an interested student.",
)

_tts_client = None
_eleven_client = None


def _get_tts_client():
    global _tts_client
    if _tts_client is None:
        _tts_client = texttospeech.TextToSpeechClient()
    return _tts_client


def _get_eleven_client():
    """Lazy-init the ElevenLabs SDK client. None if no API key is set."""
    global _eleven_client
    if not ELEVENLABS_API_KEY:
        return None
    if _eleven_client is None:
        from elevenlabs import ElevenLabs
        _eleven_client = ElevenLabs(api_key=ELEVENLABS_API_KEY)
    return _eleven_client


class RenderRequest(BaseModel):
    python_code: str
    scene_class_name: str = "GeneratedScene"
    quality: str = "l"
    audio_script: str | None = None
    # "16:9" (default) or "9:16" for vertical Shorts/Reels. When "9:16", the
    # renderer passes `-r 1080,1920` to Manim, which overrides the quality
    # preset's resolution while keeping its framerate.
    aspect_ratio: str | None = None


class ComposeSection(BaseModel):
    subtopic_index: int
    section_kind: str | None = None
    video_url: str


class ComposeRequest(BaseModel):
    session_id: str
    section_video_urls: list[ComposeSection]


def _clean_audio_text(text: str) -> str:
    """Strip markup, special characters, and formatting that TTS would read literally."""
    # Remove markdown-style formatting: *bold*, **bold**, _italic_, etc.
    text = re.sub(r'[*_~`#]', '', text)
    # Remove content in parentheses/brackets (often technical asides)
    text = re.sub(r'\([^)]*\)', '', text)
    text = re.sub(r'\[[^\]]*\]', '', text)
    # Replace math/code symbols with spoken equivalents
    text = text.replace('²', ' squared')
    text = text.replace('³', ' cubed')
    text = text.replace('≈', ' approximately equals ')
    text = text.replace('≠', ' does not equal ')
    text = text.replace('≤', ' less than or equal to ')
    text = text.replace('≥', ' greater than or equal to ')
    text = text.replace(' = ', ' equals ')
    text = text.replace(' + ', ' plus ')
    text = text.replace(' - ', ' minus ')
    text = text.replace(' / ', ' divided by ')
    text = text.replace('→', ' leads to ')
    text = text.replace('&', ' and ')
    # Remove any remaining non-speech characters
    text = re.sub(r'[{}<>|\\^]', '', text)
    # Collapse multiple spaces/newlines
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def _calc_speaking_rate(audio_script: str, target_duration: float) -> float:
    """Calculate TTS speaking_rate so narration fits the video's target_duration.

    Uses a words-per-second heuristic calibrated against Google TTS Journey
    voice at the base rate of 0.95.  The returned rate is clamped to
    Google TTS limits [0.25, 4.0].
    """
    BASE_RATE = 0.95
    WPS_AT_BASE = 2.5  # words/sec at speaking_rate=0.95 (empirically measured)
    word_count = len(audio_script.split())
    baseline_duration = word_count / WPS_AT_BASE  # estimated duration at base rate
    if target_duration <= 0 or baseline_duration <= 0:
        return BASE_RATE
    ideal_rate = BASE_RATE * (baseline_duration / target_duration)
    # Cap at 1.0× so the voice stays at natural speed.
    # If the narration is too long for the video, the merge step's
    # fallback (setpts / tpad) handles the remainder.
    clamped = max(0.7, min(1.0, ideal_rate))
    logger.info(
        "Calculated speaking_rate=%.2f for target_duration=%.1fs "
        "(words=%d, baseline=%.1fs, ideal=%.2f)",
        clamped, target_duration, word_count, baseline_duration, ideal_rate,
    )
    return clamped


def _synthesize_speech(text: str, output_path: str,
                       speaking_rate: float = 0.95) -> bool:
    """Convert text to speech. Tries ElevenLabs (Rachel) first if
    ELEVENLABS_API_KEY is set, falls back to Google TTS Journey otherwise
    (or on ElevenLabs failure). Returns True on success."""
    cleaned = _clean_audio_text(text)
    logger.info("TTS input cleaned: %d chars → %d chars", len(text), len(cleaned))

    if ELEVENLABS_API_KEY:
        ok = _synthesize_elevenlabs(cleaned, output_path, speaking_rate)
        if ok:
            return True
        logger.warning("ElevenLabs synth failed — falling back to Google TTS")

    return _synthesize_google(cleaned, output_path, speaking_rate)


def _synthesize_elevenlabs(text: str, output_path: str,
                           speaking_rate: float) -> bool:
    """ElevenLabs path. `speaking_rate` clamped to ElevenLabs' [0.7, 1.2]
    `voice_settings.speed` band. The shared `_calc_speaking_rate` already
    produces values in [0.7, 1.0] so this is a wider-but-compatible band."""
    try:
        client = _get_eleven_client()
        if client is None:
            return False
        speed = max(0.7, min(1.2, speaking_rate))
        audio_iterator = client.text_to_speech.convert(
            voice_id=ELEVENLABS_VOICE_ID,
            model_id=ELEVENLABS_MODEL_ID,
            text=text,
            voice_settings={
                "stability": 0.5,
                "similarity_boost": 0.75,
                "style": 0.0,
                "use_speaker_boost": True,
                "speed": speed,
            },
            output_format=ELEVENLABS_OUTPUT_FORMAT,
        )
        with open(output_path, "wb") as f:
            for chunk in audio_iterator:
                if chunk:
                    f.write(chunk)
        logger.info(
            "ElevenLabs synth complete: %s (voice=%s model=%s speed=%.2f)",
            output_path, ELEVENLABS_VOICE_ID, ELEVENLABS_MODEL_ID, speed,
        )
        return True
    except Exception as e:
        logger.error("ElevenLabs synth failed: %s", e)
        return False


def _synthesize_google(text: str, output_path: str,
                       speaking_rate: float) -> bool:
    """Google Cloud TTS fallback.

    Default path: Gemini-TTS preview model (model_name +
    `Callirrhoe` voice + prompt-steered tone). When GOOGLE_TTS_MODEL is
    empty we fall back to the legacy classic-voice path (Journey-D),
    which doesn't take a model_name or prompt — keeps a clean escape
    hatch for the day a preview model is yanked.

    `speaking_rate` is honoured ONLY on the legacy path. Gemini-TTS
    controls cadence via the `prompt` field, not the rate parameter,
    so we ignore it on the preview path.
    """
    try:
        client = _get_tts_client()
        use_gemini = bool(GOOGLE_TTS_MODEL)

        if use_gemini:
            synthesis_input = texttospeech.SynthesisInput(
                text=text,
                prompt=GOOGLE_TTS_PROMPT,
            )
            voice = texttospeech.VoiceSelectionParams(
                language_code=GOOGLE_TTS_LANG,
                name=GOOGLE_TTS_VOICE,
                model_name=GOOGLE_TTS_MODEL,
            )
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
            )
        else:
            synthesis_input = texttospeech.SynthesisInput(text=text)
            voice = texttospeech.VoiceSelectionParams(
                language_code=GOOGLE_TTS_LANG,
                name=GOOGLE_TTS_VOICE,
            )
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=max(0.25, min(1.0, speaking_rate)),
            )

        response = client.synthesize_speech(
            input=synthesis_input, voice=voice, audio_config=audio_config,
        )
        with open(output_path, "wb") as f:
            f.write(response.audio_content)
        logger.info(
            "Google TTS synth complete: %s (voice=%s model=%s rate=%s)",
            output_path,
            GOOGLE_TTS_VOICE,
            GOOGLE_TTS_MODEL or "classic",
            f"{speaking_rate:.2f}" if not use_gemini else "prompt-steered",
        )
        return True
    except Exception as e:
        logger.error("Google TTS synth failed: %s", e)
        return False


def _get_duration(file_path: str) -> float | None:
    """Get media duration in seconds using ffprobe."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", file_path],
            capture_output=True, text=True, timeout=10,
        )
        return float(result.stdout.strip())
    except Exception as e:
        logger.error("ffprobe failed for %s: %s", file_path, e)
        return None


def _merge_with_sync(video_path: str, audio_path: str, output_path: str) -> bool:
    """Merge video and audio by stretching video to match audio duration.

    The video is retimed via setpts so it plays for exactly the same duration
    as the audio track, keeping narration and visuals in sync.
    """
    try:
        video_dur = _get_duration(video_path)
        audio_dur = _get_duration(audio_path)
        if video_dur is None or audio_dur is None or video_dur == 0:
            return False

        ratio = audio_dur / video_dur
        logger.info("Duration sync: video=%.1fs, audio=%.1fs, ratio=%.3f",
                     video_dur, audio_dur, ratio)

        if 0.95 <= ratio <= 1.05:
            # Durations already match — straight copy, no re-encoding
            cmd = [
                "ffmpeg", "-i", video_path, "-i", audio_path,
                "-c:v", "copy", "-c:a", "aac",
                "-map", "0:v", "-map", "1:a",
                "-y", output_path,
            ]
        else:
            # Stretch/compress video to match audio duration. Without explicit
            # codec/preset/crf/bitrate flags ffmpeg falls back to defaults
            # (libx264, preset=medium, crf=23) which quietly degrades the
            # 720p30 Manim output. Pin libx264 + crf=18 (visually transparent
            # for animation) and aac@192k so the retimed branch produces the
            # same quality as the straight-copy branch above.
            logger.info("Retiming video by %.2fx to match audio", ratio)
            cmd = [
                "ffmpeg", "-i", video_path, "-i", audio_path,
                "-filter:v", f"setpts=PTS*{ratio}",
                "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                "-c:a", "aac", "-b:a", "192k",
                "-map", "0:v", "-map", "1:a",
                "-y", output_path,
            ]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            logger.error("ffmpeg merge failed: %s", result.stderr[-500:])
            return False
        return True
    except Exception as e:
        logger.error("Audio-video merge failed: %s", e)
        return False


def _tts_step(rid: str, work_dir: str, audio_script: str,
              speaking_rate: float = 0.95) -> str | None:
    """Synthesize narration at the given rate. Returns mp3 path on success, None on failure."""
    t1 = time.time()
    audio_path = os.path.join(work_dir, "narration.mp3")
    ok = _synthesize_speech(audio_script, audio_path, speaking_rate=speaking_rate)
    logger.info("[%s] TTS: %.1fs (rate=%.2f, %s)", rid, time.time() - t1,
                speaking_rate, "ok" if ok else "failed")
    return audio_path if ok else None


def _manim_step(rid: str, work_dir: str, python_code: str,
                scene_class_name: str, quality: str,
                aspect_ratio: str | None = None) -> tuple[str | None, str | None]:
    """Render the Manim scene. Returns (silent_video_path, error). On success, error is None."""
    t2 = time.time()
    scene_file = os.path.join(work_dir, "scene.py")
    with open(scene_file, "w") as f:
        f.write(python_code)

    # Make the architecture-component library importable from the scene's
    # working dir. System-design scenes do `from architecture_components
    # import *`; lecture scenes never import it. The copy is harmless if
    # unused — log and continue if it fails (e.g. file missing in tests).
    try:
        shutil.copy(
            ARCH_COMPONENTS_SRC,
            os.path.join(work_dir, "architecture_components.py"),
        )
    except Exception as exc:
        logger.warning(
            "[%s] could not copy architecture_components.py: %s", rid, exc,
        )

    cmd = ["python3", "-m", "manim", "render", f"-q{quality}",
           "--media_dir", work_dir, scene_file, scene_class_name]
    # Vertical 9:16 for Shorts/Reels: Manim's `-r W,H` flag overrides the
    # quality preset's resolution while keeping its framerate. The output
    # subdir is named by the rendered height (e.g. `1920p60` instead of
    # the default `1080p60`), so the post-render glob below has to discover
    # whichever subdir Manim actually wrote to rather than hard-coding it.
    if aspect_ratio == "9:16":
        cmd[5:5] = ["-r", "1080,1920"]

    try:
        result = subprocess.run(
            cmd,
            # 360s sized for "m" (720p30) at the longest 5-min chapter.
            # "l" finishes well under this; "h" may need more, set per env.
            capture_output=True, text=True, timeout=360, cwd=work_dir,
        )
    except subprocess.TimeoutExpired:
        logger.info("[%s] Manim render: TIMEOUT after >360s", rid)
        return None, "Render timed out (>6 min)"

    logger.info("[%s] Manim render: %.1fs (exit=%d)", rid, time.time() - t2, result.returncode)
    if result.returncode != 0:
        return None, result.stderr[-1500:]

    # Discover the actual output dir — Manim names it `{height}p{fps}` and
    # this changes when `-r` overrides resolution. There's only ever one
    # `*p*` subdir per render, so a glob is robust to both 16:9 defaults
    # and 9:16 overrides.
    scene_root = os.path.join(work_dir, "videos", "scene")
    try:
        candidates = [d for d in os.listdir(scene_root)
                      if os.path.isdir(os.path.join(scene_root, d))]
    except FileNotFoundError:
        return None, "No .mp4 produced"
    if not candidates:
        return None, "No .mp4 produced"
    vdir = os.path.join(scene_root, candidates[0])
    vfiles = [f for f in os.listdir(vdir) if f.endswith(".mp4")]
    if not vfiles:
        return None, "No .mp4 produced"
    return os.path.join(vdir, vfiles[0]), None


@app.post("/render")
async def render_video(req: RenderRequest):
    """Video-first orchestrator: render Manim → measure duration → TTS at
    adjusted rate → merge.

    By rendering the video first and adjusting the TTS speaking_rate to match
    the video's actual duration, the narration and animation stay in sync
    without post-hoc stretching or freezing.
    """
    rid = uuid.uuid4().hex[:8]
    work_dir = tempfile.mkdtemp(prefix=f"m_{rid}_")
    start = time.time()
    loop = asyncio.get_event_loop()

    try:
        # ── Step 1+2: Render Manim and synthesize TTS in parallel ────────
        # Both are subprocess/API calls — they interleave on the event loop.
        # The merge step handles any duration mismatch via setpts.
        manim_future = loop.run_in_executor(
            None, _manim_step, rid, work_dir, req.python_code,
            req.scene_class_name, req.quality, req.aspect_ratio,
        )

        tts_future = None
        if req.audio_script:
            tts_future = loop.run_in_executor(
                None, _tts_step, rid, work_dir, req.audio_script, 0.95,
            )

        # Wait for both to complete
        if tts_future:
            (silent_video, manim_err), audio_path = await asyncio.gather(
                manim_future, tts_future,
            )
        else:
            silent_video, manim_err = await manim_future
            audio_path = None

        if manim_err:
            return {"status": "error", "error": manim_err}

        upload_path = silent_video
        has_audio = False

        # ── Step 3: Merge (only if both video and audio succeeded) ──────
        if audio_path:
            t3 = time.time()
            final_video = os.path.join(work_dir, "final.mp4")
            merge_ok = await loop.run_in_executor(
                None, _merge_with_sync, silent_video, audio_path, final_video,
            )
            logger.info("[%s] FFmpeg merge: %.1fs (%s)", rid, time.time() - t3,
                        "ok" if merge_ok else "failed")
            if merge_ok:
                upload_path = final_video
                has_audio = True
            else:
                logger.warning("[%s] Audio merge failed, uploading silent video", rid)

        # ── Step 4: Upload to GCS ───────────────────────────────────────
        t4 = time.time()
        def _upload() -> str:
            client = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT"))
            blob = client.bucket(GCS_BUCKET).blob(
                f"videos/{rid}_{req.scene_class_name}.mp4"
            )
            blob.upload_from_filename(upload_path, content_type="video/mp4")
            return _public_object_url(GCS_BUCKET, blob.name)

        public_url = await loop.run_in_executor(None, _upload)
        logger.info("[%s] GCS upload: %.1fs", rid, time.time() - t4)

        total = round(time.time() - start, 1)
        logger.info("[%s] Total render: %.1fs (audio=%s)", rid, total, has_audio)
        return {"status": "success", "video_url": public_url,
                "has_audio": has_audio,
                "render_time": total}

    except Exception as e:
        return {"status": "error", "error": str(e)}
    finally:
        await loop.run_in_executor(
            None, partial(subprocess.run, ["rm", "-rf", work_dir], capture_output=True),
        )


def _download_to(work_dir: str, url: str, idx: int) -> str:
    """Download a section MP4 to local disk. Returns the local path."""
    local = os.path.join(work_dir, f"section_{idx:02d}.mp4")
    with httpx.stream("GET", url, timeout=120, follow_redirects=True) as r:
        r.raise_for_status()
        with open(local, "wb") as f:
            for chunk in r.iter_bytes(64 * 1024):
                f.write(chunk)
    return local


def _ffmpeg_concat(local_paths: list[str], output_path: str) -> tuple[bool, str | None]:
    """Concatenate MP4s in order using the ffmpeg concat demuxer.

    All inputs come from the same Manim+TTS pipeline (480p15, AAC) so codec
    is identical and we can use stream-copy mode (`-c copy`) for a cheap
    concat with no re-encoding. If that fails (codec mismatch, e.g. silent
    section without audio track) we fall back to a re-encode.
    """
    work_dir = os.path.dirname(output_path)
    list_path = os.path.join(work_dir, "concat_list.txt")
    with open(list_path, "w") as f:
        for p in local_paths:
            # ffmpeg concat demuxer requires single-quoted absolute paths.
            f.write(f"file '{p}'\n")

    cmd_copy = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", list_path, "-c", "copy", output_path,
    ]
    result = subprocess.run(cmd_copy, capture_output=True, text=True, timeout=180)
    if result.returncode == 0:
        return True, None

    logger.warning(
        "ffmpeg concat -c copy failed (%s) — falling back to re-encode",
        (result.stderr or "")[-300:],
    )
    cmd_re = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", list_path,
        # crf=18 + preset=medium matches the 720p30 retime branch — a failed
        # stream-copy must not quietly halve the stitched-output quality.
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-c:a", "aac", "-b:a", "192k",
        output_path,
    ]
    result = subprocess.run(cmd_re, capture_output=True, text=True, timeout=300)
    if result.returncode == 0:
        return True, None
    return False, (result.stderr or "ffmpeg re-encode failed")[-1500:]


@app.post("/compose")
async def compose(req: ComposeRequest):
    """Stitch the per-section MP4s into one long-form video.

    Sorts inputs by `subtopic_index` so the output order is deterministic
    regardless of which section finished rendering first. Uploads the
    stitched MP4 to GCS and returns its public URL.
    """
    if not req.section_video_urls:
        return {"status": "error", "error": "no section_video_urls"}

    rid = uuid.uuid4().hex[:8]
    work_dir = tempfile.mkdtemp(prefix=f"c_{rid}_")
    start = time.time()
    loop = asyncio.get_event_loop()

    try:
        ordered = sorted(req.section_video_urls, key=lambda s: s.subtopic_index)
        logger.info(
            "[compose %s] session=%s sections=%d order=%s",
            rid, req.session_id, len(ordered),
            [s.section_kind or s.subtopic_index for s in ordered],
        )

        # Download all sections in parallel (network-bound).
        download_tasks = [
            loop.run_in_executor(None, _download_to, work_dir, s.video_url, i)
            for i, s in enumerate(ordered)
        ]
        local_paths = await asyncio.gather(*download_tasks)
        logger.info("[compose %s] downloaded in %.1fs", rid, time.time() - start)

        # Per-section durations so the API can build accurate YouTube
        # chapter timestamps — order matches the input section order
        # (which we sorted by subtopic_index above).
        section_durations = await asyncio.gather(
            *[loop.run_in_executor(None, _get_duration, p) for p in local_paths]
        )
        section_durations = [float(d or 0.0) for d in section_durations]

        final_path = os.path.join(work_dir, "final.mp4")
        ok, err = await loop.run_in_executor(
            None, _ffmpeg_concat, local_paths, final_path,
        )
        if not ok:
            logger.error("[compose %s] ffmpeg failed: %s", rid, (err or "")[:500])
            return {"status": "error", "error": err}
        logger.info("[compose %s] concat done in %.1fs", rid, time.time() - start)

        def _upload() -> str:
            client = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT"))
            blob = client.bucket(GCS_BUCKET).blob(
                f"system-design/{req.session_id}_final.mp4"
            )
            blob.upload_from_filename(final_path, content_type="video/mp4")
            return _public_object_url(GCS_BUCKET, blob.name)

        public_url = await loop.run_in_executor(None, _upload)
        total = round(time.time() - start, 1)
        logger.info(
            "[compose %s] session=%s total=%.1fs url=%s",
            rid, req.session_id, total, public_url,
        )
        return {
            "status": "success",
            "final_video_url": public_url,
            "session_id": req.session_id,
            "compose_time": total,
            # Ordered by the same subtopic_index sort applied to inputs —
            # the caller can zip these straight onto outline.sections.
            "section_durations": section_durations,
            "section_order": [s.subtopic_index for s in ordered],
        }

    except Exception as e:
        logger.exception("[compose %s] failed: %s", rid, e)
        return {"status": "error", "error": str(e)}
    finally:
        await loop.run_in_executor(
            None, partial(subprocess.run, ["rm", "-rf", work_dir], capture_output=True),
        )


# ─────────────────────────────────────────────────────────────────────────────
# Story-mode compositor — MoviePy + AI-image scenes
#
# /render-story is the storytelling counterpart to /render. Instead of executing
# Manim code, it stitches AI-generated scene images (already uploaded to GCS by
# the agents service) into an MP4 with Ken Burns motion, an optional caption,
# crossfades between shots, and the existing TTS narration stack.
#
# This endpoint produces one *scene* MP4 per call. The full story is assembled
# downstream by reusing /compose, exactly the same way system-design sections
# are stitched into a long-form video.
# ─────────────────────────────────────────────────────────────────────────────


class StoryShot(BaseModel):
    image_url: str
    duration_seconds: float = 4.0
    motion: str = "ken_burns_zoom_in"  # ken_burns_zoom_in | zoom_out | pan_left | pan_right | static


class StoryRenderRequest(BaseModel):
    session_id: str
    scene_index: int
    shots: list[StoryShot]
    narration_text: str | None = None
    caption: str | None = None
    transition_in: str = "crossfade"  # crossfade | cut | fade


class StoryTtsRequest(BaseModel):
    """Body for /synthesize-tts. Returns a public GCS MP3 URL the Remotion
    story renderer can pull via Remotion's <Audio src=...> component."""
    session_id: str
    scene_index: int
    text: str
    target_seconds: float | None = None  # used to calc speaking rate


# Output frame dimensions. 16:9 1920x1080 matches the Manim "h" preset and the
# /compose stream-copy fast path — keeping all section MP4s at the same resolution
# means the concat demuxer can avoid a re-encode.
STORY_W = 1920
STORY_H = 1080
STORY_FPS = 30


def _download_image(work_dir: str, url: str, idx: int) -> str:
    """Pull a scene image from GCS (or any HTTP URL) to local disk."""
    from urllib.parse import urlparse
    suffix = os.path.splitext(urlparse(url).path)[1] or ".png"
    local = os.path.join(work_dir, f"shot_{idx:02d}{suffix}")
    with httpx.stream("GET", url, timeout=60, follow_redirects=True) as r:
        r.raise_for_status()
        with open(local, "wb") as f:
            for chunk in r.iter_bytes(64 * 1024):
                f.write(chunk)
    return local


def _build_shot_clip(local_path: str, duration: float, motion: str):
    """Build a single MoviePy clip for one shot, with Ken Burns / pan motion.

    The image is upscaled to 110% of the frame so the motion has room to move
    without exposing a black background. We use the `transform` callback to
    apply per-frame translation / scale.
    """
    from moviepy import ImageClip

    duration = max(0.5, float(duration))
    clip = ImageClip(local_path).with_duration(duration)

    # Fit-cover the 1920x1080 frame; over-scale by 10% so motion can pan/zoom
    # without revealing the edge.
    iw, ih = clip.size
    target_w = STORY_W * 1.10
    target_h = STORY_H * 1.10
    scale = max(target_w / iw, target_h / ih)
    base_w, base_h = iw * scale, ih * scale
    clip = clip.resized((base_w, base_h))

    # Center the over-scaled image, then nudge over time for the chosen motion.
    cx = (STORY_W - base_w) / 2
    cy = (STORY_H - base_h) / 2

    if motion == "ken_burns_zoom_in":
        def _pos(t: float):
            # Slow zoom-in: scale grows ~6% over the shot, centered.
            growth = 1.0 + 0.06 * (t / duration)
            w_now = base_w * growth
            h_now = base_h * growth
            return ((STORY_W - w_now) / 2, (STORY_H - h_now) / 2)

        def _resize(t: float):
            return 1.0 + 0.06 * (t / duration)

        clip = clip.resized(_resize).with_position(_pos)
    elif motion == "zoom_out":
        def _resize(t: float):
            return 1.06 - 0.06 * (t / duration)
        clip = clip.resized(_resize).with_position(("center", "center"))
    elif motion == "pan_left":
        # Drift the over-scaled image leftward across the shot.
        drift = base_w - STORY_W
        clip = clip.with_position(lambda t: (cx - drift * (t / duration) * 0.3, cy))
    elif motion == "pan_right":
        drift = base_w - STORY_W
        clip = clip.with_position(lambda t: (cx + drift * (t / duration) * 0.3, cy))
    else:  # "static"
        clip = clip.with_position(("center", "center"))

    return clip


def _build_caption_clip(text: str, duration: float):
    """Lower-third caption. Returns None on failure (TextClip needs ImageMagick
    or a font file; we fall back gracefully so a missing font doesn't kill the
    render)."""
    if not text:
        return None
    try:
        from moviepy import TextClip
        # MoviePy 2.x defaults to Pillow-based rendering — no ImageMagick needed.
        # font=None lets Pillow pick a default; tweak via env if a specific
        # font is mounted into the renderer image.
        font_path = os.getenv("STORY_CAPTION_FONT") or None
        clip = TextClip(
            text=text,
            font=font_path,
            font_size=56,
            color="white",
            stroke_color="black",
            stroke_width=3,
            size=(int(STORY_W * 0.85), None),
            method="caption",
        ).with_duration(duration).with_position(("center", STORY_H - 220))
        return clip
    except Exception as exc:
        logger.warning("Caption clip build failed (continuing without): %s", exc)
        return None


def _composite_scene_video(
    local_paths: list[str],
    shots: list[StoryShot],
    caption: str | None,
    transition_in: str,
    output_path: str,
) -> tuple[bool, float | None, str | None]:
    """Build the silent MP4 for one story scene. Returns (ok, duration, error)."""
    from moviepy import CompositeVideoClip, concatenate_videoclips, ColorClip

    try:
        clips = [
            _build_shot_clip(p, s.duration_seconds, s.motion)
            for p, s in zip(local_paths, shots)
        ]

        # Crossfade between shots (1.5x cheaper than a fade-to-black) — only
        # makes sense when there are 2+ shots.
        if len(clips) > 1:
            fade = 0.6
            faded = [clips[0]]
            for c in clips[1:]:
                faded.append(c.with_effects([__import__("moviepy.video.fx", fromlist=["CrossFadeIn"]).CrossFadeIn(fade)]))
            timeline = concatenate_videoclips(faded, method="compose", padding=-fade)
        else:
            timeline = clips[0]

        # Lay caption over the full timeline if present.
        layers = [timeline]
        cap = _build_caption_clip(caption or "", timeline.duration)
        if cap is not None:
            layers.append(cap)

        # Black background guarantees no transparency leaks at the edges.
        bg = ColorClip(size=(STORY_W, STORY_H), color=(0, 0, 0), duration=timeline.duration)
        final = CompositeVideoClip([bg, *layers], size=(STORY_W, STORY_H))

        # Apply transition_in fade to the whole scene (so adjacent scenes
        # blend cleanly when /compose stitches them).
        if transition_in == "crossfade" or transition_in == "fade":
            from moviepy.video.fx import FadeIn
            final = final.with_effects([FadeIn(0.4)])

        final.write_videofile(
            output_path,
            fps=STORY_FPS,
            codec="libx264",
            audio=False,
            preset="medium",
            # crf=20 matches the visually-transparent target the Manim retime
            # branch uses; story imagery is more textured so we stay close.
            ffmpeg_params=["-crf", "20", "-pix_fmt", "yuv420p"],
            threads=2,
            logger=None,
        )

        return True, float(final.duration), None
    except Exception as exc:
        logger.exception("MoviePy composite failed: %s", exc)
        return False, None, str(exc)


@app.post("/render-story")
async def render_story(req: StoryRenderRequest):
    """Compose one story scene from AI-generated images + narration + caption.

    Mirrors /render's contract: returns {status, video_url, has_audio,
    render_time}. Produces one MP4 per scene; the per-scene MP4s are stitched
    into the final story by /compose, the same path system-design uses.
    """
    if not req.shots:
        return {"status": "error", "error": "no shots provided"}

    rid = uuid.uuid4().hex[:8]
    work_dir = tempfile.mkdtemp(prefix=f"s_{rid}_")
    start = time.time()
    loop = asyncio.get_event_loop()

    try:
        # ── Step 1: download images and synthesize TTS in parallel ───────
        async def _download_all() -> list[str]:
            tasks = [
                loop.run_in_executor(None, _download_image, work_dir, s.image_url, i)
                for i, s in enumerate(req.shots)
            ]
            return await asyncio.gather(*tasks)

        download_future = _download_all()
        tts_future = None
        if req.narration_text:
            tts_future = loop.run_in_executor(
                None, _tts_step, rid, work_dir, req.narration_text, 0.95,
            )

        if tts_future:
            local_paths, audio_path = await asyncio.gather(download_future, tts_future)
        else:
            local_paths = await download_future
            audio_path = None

        logger.info(
            "[story %s] downloaded %d images in %.1fs (audio=%s)",
            rid, len(local_paths), time.time() - start,
            "ok" if audio_path else "skipped",
        )

        # ── Step 2: composite the silent scene video ─────────────────────
        t2 = time.time()
        silent_path = os.path.join(work_dir, "scene.mp4")
        ok, video_dur, err = await loop.run_in_executor(
            None, _composite_scene_video,
            local_paths, req.shots, req.caption,
            req.transition_in, silent_path,
        )
        if not ok:
            return {"status": "error", "error": err or "composite failed"}
        logger.info("[story %s] composited %.1fs video in %.1fs",
                    rid, video_dur or 0, time.time() - t2)

        upload_path = silent_path
        has_audio = False

        # ── Step 3: merge narration with sync (reuse Manim path) ─────────
        if audio_path:
            t3 = time.time()
            final_video = os.path.join(work_dir, "final.mp4")
            merge_ok = await loop.run_in_executor(
                None, _merge_with_sync, silent_path, audio_path, final_video,
            )
            logger.info("[story %s] FFmpeg merge: %.1fs (%s)",
                        rid, time.time() - t3, "ok" if merge_ok else "failed")
            if merge_ok:
                upload_path = final_video
                has_audio = True
            else:
                logger.warning("[story %s] merge failed, uploading silent video", rid)

        # ── Step 4: upload to GCS ───────────────────────────────────────
        t4 = time.time()
        def _upload() -> str:
            client = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT"))
            blob = client.bucket(GCS_BUCKET).blob(
                f"stories/{req.session_id}/scene_{req.scene_index:02d}_{rid}.mp4"
            )
            blob.upload_from_filename(upload_path, content_type="video/mp4")
            return _public_object_url(GCS_BUCKET, blob.name)

        public_url = await loop.run_in_executor(None, _upload)
        logger.info("[story %s] GCS upload: %.1fs", rid, time.time() - t4)

        total = round(time.time() - start, 1)
        logger.info("[story %s] Total render: %.1fs (audio=%s)", rid, total, has_audio)
        return {
            "status": "success",
            "video_url": public_url,
            "has_audio": has_audio,
            "render_time": total,
        }

    except Exception as e:
        logger.exception("[story %s] failed: %s", rid, e)
        return {"status": "error", "error": str(e)}
    finally:
        await loop.run_in_executor(
            None, partial(subprocess.run, ["rm", "-rf", work_dir], capture_output=True),
        )


@app.post("/synthesize-tts")
async def synthesize_tts(req: StoryTtsRequest):
    """Run TTS on `text`, upload the MP3 to GCS, return the public URL.

    Used by the Remotion (`animated_remotion`) tier — the Node renderer
    can't easily ship ElevenLabs / Google TTS, so this endpoint is the
    Python renderer acting as a TTS specialist for it. The Remotion
    composition then loads the MP3 via Remotion's native <Audio> tag,
    which mixes it into the final MP4 in one render pass.

    Reuses _synthesize_speech() and _calc_speaking_rate() exactly as
    /render-story does — no fork.
    """
    rid = uuid.uuid4().hex[:8]
    work_dir = tempfile.mkdtemp(prefix=f"t_{rid}_")
    start = time.time()
    loop = asyncio.get_event_loop()

    try:
        cleaned = (req.text or "").strip()
        if not cleaned:
            return {"status": "error", "error": "text is empty"}

        rate = _calc_speaking_rate(cleaned, req.target_seconds or 0.0)
        audio_path = await loop.run_in_executor(
            None, _tts_step, rid, work_dir, cleaned, rate,
        )
        if not audio_path:
            return {"status": "error", "error": "TTS synthesis failed"}

        def _upload() -> str:
            client = storage.Client(project=os.getenv("GOOGLE_CLOUD_PROJECT"))
            blob = client.bucket(GCS_BUCKET).blob(
                f"stories/{req.session_id}/audio_{req.scene_index:02d}_{rid}.mp3"
            )
            blob.upload_from_filename(audio_path, content_type="audio/mpeg")
            return _public_object_url(GCS_BUCKET, blob.name)

        # Measure the local MP3 BEFORE upload — the caller (asset
        # generator) uses this to extend the Remotion scene's duration so
        # narration never gets cut mid-sentence by a too-short video.
        audio_duration = await loop.run_in_executor(
            None, _get_duration, audio_path,
        )

        public_url = await loop.run_in_executor(None, _upload)
        total = round(time.time() - start, 1)
        logger.info(
            "[tts %s] session=%s scene=%d total=%.1fs audio_dur=%.1fs url=%s",
            rid, req.session_id, req.scene_index, total,
            audio_duration or -1.0, public_url,
        )
        return {
            "status": "success",
            "audio_url": public_url,
            "audio_duration_seconds": audio_duration,
            "render_time": total,
        }
    except Exception as e:
        logger.exception("[tts %s] failed: %s", rid, e)
        return {"status": "error", "error": str(e)}
    finally:
        await loop.run_in_executor(
            None, partial(subprocess.run, ["rm", "-rf", work_dir], capture_output=True),
        )


@app.get("/health")
async def health():
    r = subprocess.run(["python3", "-c", "import manim; print(manim.__version__)"],
                       capture_output=True, text=True, timeout=10)
    return {"status": "ok", "manim": r.stdout.strip()}
