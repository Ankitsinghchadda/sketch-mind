"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import HookPlayer from "../../components/HookPlayer";
import { useAuth } from "../../auth-context";
import {
  API_URL,
  FinalVideoCard,
  SectionRow,
  retryChapter,
  reviseChapter,
  type SectionState,
  type WsState,
} from "../shared";

// YouTube asset payload — mirrors _assets_response() in services/api/main.py.
type YoutubeStatus =
  | "pending"
  | "uploading"
  | "published"
  | "failed"
  | null;

type YoutubeAssets = {
  session_id: string;
  topic: string | null;
  final_video_url: string | null;
  thumbnail_url: string | null;
  title: string | null;
  description: string | null;
  tags: string[];
  chapters: string[];
  status: YoutubeStatus;
  youtube_url: string | null;
  youtube_video_id: string | null;
  error: string | null;
  published_at: string | null;
};

function CopyButton({ text, label }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const onClick = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // ignore
    }
  };
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        background: copied ? "rgba(34,197,94,0.18)" : "rgba(255,255,255,0.06)",
        color: copied ? "#86efac" : "#c4b5fd",
        border: "1px solid rgba(255,255,255,0.1)",
        padding: "0.3rem 0.65rem",
        borderRadius: 6,
        fontSize: "0.75rem",
        fontWeight: 600,
        cursor: "pointer",
        whiteSpace: "nowrap",
      }}
    >
      {copied ? "Copied" : label || "Copy"}
    </button>
  );
}

function YouTubePublishCard({
  sessionId,
  finalUrl,
}: {
  sessionId: string;
  finalUrl: string | null;
}) {
  const [assets, setAssets] = useState<YoutubeAssets | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [submitErr, setSubmitErr] = useState<string | null>(null);

  const fetchAssets = useCallback(async () => {
    try {
      const r = await fetch(
        `${API_URL}/api/system-design/${sessionId}/youtube-assets`,
      );
      if (r.ok) setAssets((await r.json()) as YoutubeAssets);
    } catch {
      // ignore — will retry on next poll
    } finally {
      setLoaded(true);
    }
  }, [sessionId]);

  useEffect(() => {
    fetchAssets();
  }, [fetchAssets]);

  // Poll while a publish is in flight.
  useEffect(() => {
    if (assets?.status !== "pending" && assets?.status !== "uploading") return;
    const t = setInterval(fetchAssets, 4000);
    return () => clearInterval(t);
  }, [assets?.status, fetchAssets]);

  const prepare = async (regenerate: boolean) => {
    setSubmitErr(null);
    setPreparing(true);
    try {
      const r = await fetch(
        `${API_URL}/api/system-design/${sessionId}/prepare-youtube${regenerate ? "?regenerate=true" : ""}`,
        { method: "POST" },
      );
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `Prepare failed (HTTP ${r.status})`);
      }
      const data = (await r.json()) as YoutubeAssets;
      setAssets(data);
    } catch (e: unknown) {
      setSubmitErr(e instanceof Error ? e.message : "Prepare failed");
    } finally {
      setPreparing(false);
    }
  };

  const publish = async () => {
    setSubmitErr(null);
    setPublishing(true);
    try {
      const r = await fetch(
        `${API_URL}/api/system-design/${sessionId}/publish-youtube`,
        { method: "POST" },
      );
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `Publish failed (HTTP ${r.status})`);
      }
      // Optimistic — next poll confirms.
      setAssets((prev) =>
        prev ? { ...prev, status: "pending", error: null } : prev,
      );
      fetchAssets();
    } catch (e: unknown) {
      setSubmitErr(e instanceof Error ? e.message : "Publish failed");
    } finally {
      setPublishing(false);
    }
  };

  if (!finalUrl) return null;
  if (!loaded) return null;

  const cardOuter: React.CSSProperties = {
    background: "rgba(255,255,255,0.03)",
    border: "1px solid rgba(255,255,255,0.08)",
    borderRadius: 12,
    padding: "1.1rem 1.25rem",
    margin: "1.25rem 0",
  };

  const sectionLabel: React.CSSProperties = {
    fontSize: "0.68rem",
    letterSpacing: "0.1em",
    textTransform: "uppercase",
    fontWeight: 700,
    color: "#a78bfa",
    marginBottom: 6,
  };

  const status = assets?.status ?? null;
  const havePrepared = !!assets?.title;
  const isPublished = status === "published" && !!assets?.youtube_url;
  const isUploading = status === "pending" || status === "uploading";

  // EMPTY STATE — assets never prepared.
  if (!havePrepared && !isUploading) {
    return (
      <div style={cardOuter}>
        <div style={sectionLabel}>YouTube</div>
        <div
          style={{
            color: "#e9e9ec",
            fontSize: "0.95rem",
            marginBottom: "0.85rem",
          }}
        >
          Generate an AI-written title, description, and tags with chapters
          for each subtopic. Preview them on this page; then either publish
          in one click or download / copy them and upload to YouTube manually.
        </div>
        {submitErr && (
          <div
            style={{
              color: "#fca5a5",
              fontSize: "0.8rem",
              marginBottom: "0.85rem",
            }}
          >
            {submitErr}
          </div>
        )}
        <button
          type="button"
          onClick={() => prepare(false)}
          disabled={preparing}
          style={{
            background: preparing ? "rgba(167,139,250,0.4)" : "#7c3aed",
            color: "#fff",
            border: "none",
            padding: "0.6rem 1.1rem",
            borderRadius: 8,
            fontWeight: 600,
            fontSize: "0.9rem",
            cursor: preparing ? "default" : "pointer",
          }}
        >
          {preparing ? "Generating..." : "Prepare YouTube assets"}
        </button>
      </div>
    );
  }

  return (
    <div style={cardOuter}>
      <div
        style={{
          display: "flex",
          alignItems: "baseline",
          justifyContent: "space-between",
          gap: "0.5rem",
          marginBottom: "0.85rem",
        }}
      >
        <div style={sectionLabel}>YouTube assets</div>
        {havePrepared && !isUploading && !isPublished && (
          <button
            type="button"
            onClick={() => prepare(true)}
            disabled={preparing}
            style={{
              background: "transparent",
              color: "#a5b4fc",
              border: "1px solid rgba(165,180,252,0.3)",
              padding: "0.25rem 0.6rem",
              borderRadius: 6,
              fontSize: "0.72rem",
              fontWeight: 600,
              cursor: preparing ? "default" : "pointer",
            }}
          >
            {preparing ? "Regenerating..." : "Regenerate"}
          </button>
        )}
      </div>

      {/* Thumbnail generation disabled — YouTube auto-picks a keyframe. */}
      {finalUrl && (
        <div style={{ marginBottom: "1rem" }}>
          <a
            href={finalUrl}
            download={`${sessionId}.mp4`}
            target="_blank"
            rel="noopener noreferrer"
            style={{
              display: "inline-block",
              background: "rgba(255,255,255,0.06)",
              color: "#c4b5fd",
              border: "1px solid rgba(255,255,255,0.1)",
              padding: "0.4rem 0.75rem",
              borderRadius: 6,
              fontSize: "0.78rem",
              fontWeight: 600,
              textDecoration: "none",
            }}
          >
            ⬇ Download MP4
          </a>
        </div>
      )}

      {/* Title */}
      {assets?.title && (
        <div style={{ marginBottom: "0.85rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              marginBottom: 4,
            }}
          >
            <span style={{ ...sectionLabel, marginBottom: 0 }}>Title</span>
            <span
              style={{
                color: "#9ca3af",
                fontSize: "0.7rem",
              }}
            >
              {assets.title.length} / 100
            </span>
          </div>
          <div
            style={{
              display: "flex",
              alignItems: "flex-start",
              gap: "0.5rem",
              background: "rgba(0,0,0,0.25)",
              border: "1px solid rgba(255,255,255,0.06)",
              borderRadius: 8,
              padding: "0.6rem 0.75rem",
            }}
          >
            <div
              style={{
                flex: 1,
                color: "#e9e9ec",
                fontSize: "0.95rem",
                lineHeight: 1.4,
              }}
            >
              {assets.title}
            </div>
            <CopyButton text={assets.title} />
          </div>
        </div>
      )}

      {/* Description */}
      {assets?.description && (
        <div style={{ marginBottom: "0.85rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              marginBottom: 4,
            }}
          >
            <span style={{ ...sectionLabel, marginBottom: 0 }}>Description</span>
            <CopyButton text={assets.description} />
          </div>
          <textarea
            readOnly
            value={assets.description}
            style={{
              width: "100%",
              minHeight: 180,
              background: "rgba(0,0,0,0.25)",
              border: "1px solid rgba(255,255,255,0.06)",
              borderRadius: 8,
              padding: "0.65rem 0.8rem",
              color: "#e9e9ec",
              fontSize: "0.85rem",
              fontFamily: "inherit",
              lineHeight: 1.5,
              resize: "vertical",
              boxSizing: "border-box",
            }}
          />
        </div>
      )}

      {/* Tags */}
      {assets?.tags && assets.tags.length > 0 && (
        <div style={{ marginBottom: "1rem" }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
              marginBottom: 4,
            }}
          >
            <span style={{ ...sectionLabel, marginBottom: 0 }}>
              Tags ({assets.tags.length})
            </span>
            <CopyButton text={assets.tags.join(", ")} label="Copy CSV" />
          </div>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 6,
            }}
          >
            {assets.tags.map((t) => (
              <span
                key={t}
                style={{
                  background: "rgba(167,139,250,0.12)",
                  color: "#c4b5fd",
                  border: "1px solid rgba(167,139,250,0.2)",
                  padding: "0.18rem 0.55rem",
                  borderRadius: 999,
                  fontSize: "0.75rem",
                }}
              >
                {t}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Publish action / status */}
      <div
        style={{
          marginTop: "0.75rem",
          padding: "0.85rem 1rem",
          background: "rgba(220,38,38,0.06)",
          border: "1px solid rgba(220,38,38,0.18)",
          borderRadius: 8,
          display: "flex",
          alignItems: "center",
          gap: "0.85rem",
          flexWrap: "wrap",
        }}
      >
        {isPublished ? (
          <>
            <div
              style={{
                fontSize: "0.7rem",
                letterSpacing: "0.08em",
                textTransform: "uppercase",
                color: "#86efac",
                fontWeight: 700,
              }}
            >
              Published
            </div>
            <a
              href={assets!.youtube_url!}
              target="_blank"
              rel="noopener noreferrer"
              style={{
                color: "#fca5a5",
                fontSize: "0.95rem",
                fontWeight: 600,
                textDecoration: "none",
              }}
            >
              Watch on YouTube →
            </a>
            <code style={{ color: "#9ca3af", fontSize: "0.75rem" }}>
              {assets?.youtube_video_id}
            </code>
          </>
        ) : isUploading ? (
          <>
            <div
              style={{
                width: 16,
                height: 16,
                border: "2px solid rgba(255,255,255,0.15)",
                borderTopColor: "#fca5a5",
                borderRadius: "50%",
                animation: "spin 0.8s linear infinite",
              }}
            />
            <div style={{ color: "#fca5a5", fontSize: "0.9rem" }}>
              {status === "pending"
                ? "Queued for upload..."
                : "Uploading to YouTube..."}
            </div>
            <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
          </>
        ) : (
          <>
            <div style={{ flex: 1, minWidth: 200, color: "#fca5a5", fontSize: "0.9rem" }}>
              {status === "failed"
                ? "Last publish attempt failed."
                : "Ready to publish to YouTube."}
              {status === "failed" && assets?.error && (
                <div style={{ color: "#9ca3af", fontSize: "0.78rem", marginTop: 4 }}>
                  {assets.error}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={publish}
              disabled={publishing}
              style={{
                background: publishing ? "rgba(220,38,38,0.4)" : "#dc2626",
                color: "#fff",
                border: "none",
                padding: "0.55rem 1.05rem",
                borderRadius: 8,
                fontWeight: 600,
                fontSize: "0.88rem",
                cursor: publishing ? "default" : "pointer",
              }}
            >
              {publishing
                ? "Submitting..."
                : status === "failed"
                  ? "Retry publish"
                  : "Publish to YouTube"}
            </button>
          </>
        )}
      </div>
      {submitErr && (
        <div
          style={{
            color: "#fca5a5",
            fontSize: "0.8rem",
            marginTop: 8,
          }}
        >
          {submitErr}
        </div>
      )}
    </div>
  );
}

// Permalink page for an existing system-design video.
//
// The route is /system-design/<parent_id>. The page connects to the same
// WebSocket the live-generation page uses (`/ws/status/{id}`); the server
// closes that socket once the parent is in a terminal state, but we
// re-open it whenever a chapter revision is submitted so the user sees the
// chapter cycle through editing → coding → narrating → rendering and the
// parent flip back to stitching.
export default function SystemDesignPermalink({
  params,
}: {
  params: { id: string };
}) {
  const sessionId = params.id;
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();
  const [state, setState] = useState<WsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [wsEpoch, setWsEpoch] = useState(0);
  const wsRef = useRef<WebSocket | null>(null);

  // System-design is admin-only — redirect non-admins after auth resolves.
  useEffect(() => {
    if (!authLoading && !user?.is_admin) router.replace("/");
  }, [authLoading, user?.is_admin, router]);

  useEffect(() => {
    if (!sessionId) return;
    setError(null);
    const wsUrl = API_URL.replace(/^http/, "ws") + `/ws/status/${sessionId}`;
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.stage === "unknown") {
          setNotFound(true);
          return;
        }
        setState(msg as WsState);
      } catch {
        // ignore parse errors
      }
    };
    ws.onerror = () => setError("Lost connection to server");
    return () => {
      ws.close();
      wsRef.current = null;
    };
    // wsEpoch in deps so submit revision can re-open the socket after
    // the server closed it on a previous terminal state.
  }, [sessionId, wsEpoch]);

  const revise = async (index: number, feedback: string) => {
    await reviseChapter(sessionId, index, feedback);
    // Server flipped the parent back to processing; re-open the WS so the
    // user sees live chapter restaging + final-video re-stitching.
    setWsEpoch((e) => e + 1);
  };

  const retry = async (index: number) => {
    await retryChapter(sessionId, index);
    setWsEpoch((e) => e + 1);
  };

  const sections: SectionState[] =
    state?.subtopics?.slice().sort((a, b) => a.index - b.index) ?? [];

  const finalUrl = state?.final_video_url ?? null;
  const isFailed = state?.stage === "failed";
  const isWrongType =
    state?.video_type !== undefined && state.video_type !== "system_design";

  return (
    <main
      style={{
        minHeight: "100vh",
        background:
          "radial-gradient(ellipse at top, rgba(79,70,229,0.18), transparent 60%), #0a0a0c",
        color: "#e9e9ec",
        padding: "3rem 1.5rem 6rem",
      }}
    >
      <div style={{ maxWidth: 940, margin: "0 auto" }}>
        <a
          href="/system-design"
          style={{
            color: "#a5b4fc",
            textDecoration: "none",
            fontSize: "0.9rem",
          }}
        >
          &larr; Back to System Design
        </a>

        <h1
          style={{
            fontSize: "2.4rem",
            margin: "0.75rem 0 0.25rem",
            letterSpacing: "-0.02em",
          }}
        >
          {state?.topic || "System Design Video"}
        </h1>
        <p
          style={{
            color: "#9ca3af",
            fontSize: "0.85rem",
            marginBottom: "2rem",
          }}
        >
          Permalink ·{" "}
          <code style={{ color: "#c4b5fd", fontSize: "0.78rem" }}>
            {sessionId}
          </code>
        </p>

        {notFound && (
          <div
            style={{
              background: "rgba(239,68,68,0.12)",
              border: "1px solid rgba(239,68,68,0.3)",
              borderRadius: 10,
              padding: "1rem 1.25rem",
              color: "#fca5a5",
            }}
          >
            Video not found. The id <code>{sessionId}</code> doesn&rsquo;t
            exist (or has been removed).
          </div>
        )}

        {isWrongType && state && (
          <div
            style={{
              background: "rgba(250,204,21,0.08)",
              border: "1px solid rgba(250,204,21,0.25)",
              borderRadius: 10,
              padding: "1rem 1.25rem",
              color: "#fde68a",
            }}
          >
            This isn&rsquo;t a system-design video — it was generated via the
            standard <code>/api/generate</code> flow. Permalink revisions
            are only available for system-design videos.
          </div>
        )}

        {error && (
          <div
            style={{
              background: "rgba(239,68,68,0.12)",
              border: "1px solid rgba(239,68,68,0.3)",
              borderRadius: 10,
              padding: "0.85rem 1rem",
              marginBottom: "1.5rem",
              color: "#fca5a5",
            }}
          >
            {error}
          </div>
        )}

        {!notFound && !isWrongType && state && (
          <>
            {(state.hook_video_url || state.hook_stage) && (
              <HookPlayer
                hookVideoUrl={state.hook_video_url}
                hookStage={state.hook_stage}
                hookMessage={state.hook_message}
              />
            )}

            <FinalVideoCard
              state={state}
              sections={sections}
              finalUrl={finalUrl}
            />

            <YouTubePublishCard sessionId={sessionId} finalUrl={finalUrl} />

            {isFailed && (
              <div
                style={{
                  background: "rgba(239,68,68,0.12)",
                  border: "1px solid rgba(239,68,68,0.3)",
                  borderRadius: 10,
                  padding: "0.85rem 1rem",
                  marginBottom: "1.5rem",
                  color: "#fca5a5",
                }}
              >
                Generation failed: {state.error || "unknown error"}
              </div>
            )}

            <div
              style={{
                margin: "2rem 0 0.75rem",
                color: "#9ca3af",
                fontSize: "0.85rem",
                display: "flex",
                alignItems: "center",
                gap: "0.5rem",
              }}
            >
              <span
                style={{
                  textTransform: "uppercase",
                  letterSpacing: "0.08em",
                  fontWeight: 700,
                  color: "#a78bfa",
                  fontSize: "0.7rem",
                }}
              >
                Chapters
              </span>
              <span
                style={{
                  flex: 1,
                  borderBottom: "1px solid rgba(255,255,255,0.08)",
                }}
              />
              <span>
                {sections.filter((s) => s.video_url).length} /{" "}
                {sections.length || 5} ready
              </span>
            </div>

            <div
              style={{
                display: "flex",
                flexDirection: "column",
                gap: "0.85rem",
              }}
            >
              {sections.length === 0 && (
                <div style={{ color: "#9ca3af", fontSize: "0.9rem" }}>
                  Loading chapters...
                </div>
              )}
              {sections.map((s) => (
                <SectionRow
                  key={s.index}
                  section={s}
                  onRevise={(feedback) => revise(s.index, feedback)}
                  onRetry={() => retry(s.index)}
                />
              ))}
            </div>
          </>
        )}

        {!state && !notFound && !error && (
          <div
            style={{
              color: "#9ca3af",
              fontSize: "0.9rem",
              padding: "2rem",
              textAlign: "center",
            }}
          >
            Loading...
          </div>
        )}
      </div>
    </main>
  );
}
