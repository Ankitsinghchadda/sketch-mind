"use client";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../auth-context";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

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

export default function HomeYouTubePanel({
  sessionId,
  selectedIndices,
  totalCount,
  canCompile,
  videoType,
}: {
  sessionId: string;
  selectedIndices: number[];
  totalCount: number;
  canCompile: boolean;
  // "shorts" → single-video flow. Skips the compile step (the API has
  // already promoted the only child's video_url to `final_video_url` via
  // finalize_if_all_done) and renders the player vertically. Anything
  // else → existing multi-scene compile-then-publish flow.
  videoType?: string;
}) {
  const { user, token } = useAuth();
  const isShorts = videoType === "shorts";
  const [finalUrl, setFinalUrl] = useState<string | null>(null);
  const [composing, setComposing] = useState(false);
  const [composeErr, setComposeErr] = useState<string | null>(null);
  const [includeHook, setIncludeHook] = useState(true);

  const [assets, setAssets] = useState<YoutubeAssets | null>(null);
  const [assetsLoaded, setAssetsLoaded] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [submitErr, setSubmitErr] = useState<string | null>(null);

  // Reset when the user starts a new generation (sessionId change).
  useEffect(() => {
    setFinalUrl(null);
    setComposeErr(null);
    setAssets(null);
    setAssetsLoaded(false);
    setSubmitErr(null);
  }, [sessionId]);

  const fetchAssets = useCallback(async () => {
    if (!token) return;
    try {
      const r = await fetch(
        `${API_URL}/api/sessions/${sessionId}/youtube-assets`,
        { headers: { Authorization: `Bearer ${token}` } },
      );
      if (r.ok) {
        const data = (await r.json()) as YoutubeAssets;
        setAssets(data);
        // For shorts, seed finalUrl directly from the persisted
        // final_video_url — there is no compile step to run.
        if (isShorts && data.final_video_url) {
          setFinalUrl(data.final_video_url);
        }
      }
    } catch {
      // ignore; will retry on next poll
    } finally {
      setAssetsLoaded(true);
    }
  }, [sessionId, isShorts, token]);

  // Shorts: fetch assets on mount so `finalUrl` populates from the
  // persisted single-video URL — bypassing the compile-then-publish
  // ceremony the multi-scene modes need.
  useEffect(() => {
    if (isShorts) fetchAssets();
  }, [isShorts, fetchAssets]);

  // Poll while a publish is in flight.
  useEffect(() => {
    if (!finalUrl) return;
    if (assets?.status !== "pending" && assets?.status !== "uploading") return;
    const t = setInterval(fetchAssets, 4000);
    return () => clearInterval(t);
  }, [finalUrl, assets?.status, fetchAssets]);

  const compile = async () => {
    setComposeErr(null);
    setComposing(true);
    try {
      const r = await fetch(`${API_URL}/api/sessions/${sessionId}/compose`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          selected_indices: selectedIndices,
          include_hook: includeHook,
        }),
      });
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `Compile failed (HTTP ${r.status})`);
      }
      const data = (await r.json()) as { final_video_url: string };
      setFinalUrl(data.final_video_url);
      // Pull any pre-existing youtube assets row (most likely empty).
      fetchAssets();
    } catch (e: unknown) {
      setComposeErr(e instanceof Error ? e.message : "Compile failed");
    } finally {
      setComposing(false);
    }
  };

  const prepare = async (regenerate: boolean) => {
    setSubmitErr(null);
    setPreparing(true);
    try {
      const r = await fetch(
        `${API_URL}/api/sessions/${sessionId}/prepare-youtube${regenerate ? "?regenerate=true" : ""}`,
        {
          method: "POST",
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        },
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
        `${API_URL}/api/sessions/${sessionId}/publish-youtube`,
        {
          method: "POST",
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
        },
      );
      if (!r.ok) {
        const body = await r.json().catch(() => ({}));
        throw new Error(body.detail || `Publish failed (HTTP ${r.status})`);
      }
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

  // YouTube publish is admin-only. Hide the entire panel for everyone
  // else — backend returns 403 anyway, so there's nothing useful to show.
  if (!user?.is_admin) return null;

  const cardOuter: React.CSSProperties = {
    background: "rgba(255,255,255,0.03)",
    border: "1px solid rgba(255,255,255,0.08)",
    borderRadius: 12,
    padding: "1.1rem 1.25rem",
    margin: "1.5rem 0",
  };

  const sectionLabel: React.CSSProperties = {
    fontSize: "0.68rem",
    letterSpacing: "0.1em",
    textTransform: "uppercase",
    fontWeight: 700,
    color: "#a78bfa",
    marginBottom: 6,
  };

  // SHORTS: there is no compile step — the API already promoted the
  // single child video's URL to final_video_url. Render nothing while the
  // initial /youtube-assets fetch is in flight; once finalUrl arrives, the
  // existing STATE 2 prepare/publish flow takes over below.
  if (isShorts && !finalUrl) {
    return null;
  }

  // STATE 1: nothing compiled yet — show compile CTA. Multi-scene modes only.
  if (!finalUrl) {
    const disabled = !canCompile || selectedIndices.length < 2 || composing;
    return (
      <div style={cardOuter}>
        <div style={sectionLabel}>Compile & Publish</div>
        <div
          style={{
            color: "#e9e9ec",
            fontSize: "0.95rem",
            marginBottom: "0.85rem",
          }}
        >
          Pick the videos you like above, then stitch them into one MP4 you
          can publish to YouTube.{" "}
          <span style={{ color: "#9ca3af" }}>
            ({selectedIndices.length} of {totalCount} selected)
          </span>
        </div>
        {composeErr && (
          <div
            style={{
              color: "#fca5a5",
              fontSize: "0.8rem",
              marginBottom: "0.85rem",
            }}
          >
            {composeErr}
          </div>
        )}
        <label
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
            color: "#e9e9ec",
            fontSize: "0.85rem",
            marginBottom: "0.85rem",
            cursor: "pointer",
            userSelect: "none",
          }}
        >
          <input
            type="checkbox"
            checked={includeHook}
            onChange={(e) => setIncludeHook(e.target.checked)}
            style={{ accentColor: "#7c3aed" }}
          />
          Include intro hook
          <span style={{ color: "#9ca3af", fontSize: "0.78rem" }}>
            (Problem-Agitator-Solution opener, if available)
          </span>
        </label>
        <button
          type="button"
          onClick={compile}
          disabled={disabled}
          style={{
            background: disabled ? "rgba(124,58,237,0.35)" : "#7c3aed",
            color: "#fff",
            border: "none",
            padding: "0.6rem 1.1rem",
            borderRadius: 8,
            fontWeight: 600,
            fontSize: "0.9rem",
            cursor: disabled ? "default" : "pointer",
          }}
        >
          {composing
            ? "Stitching..."
            : selectedIndices.length < 2
              ? "Select at least 2 videos to compile"
              : `Compile ${selectedIndices.length} videos`}
        </button>
      </div>
    );
  }

  const status = assets?.status ?? null;
  const havePrepared = !!assets?.title;
  const isPublished = status === "published" && !!assets?.youtube_url;
  const isUploading = status === "pending" || status === "uploading";

  // STATE 2: compiled — show final video + (prepare → publish) flow.
  return (
    <div style={cardOuter}>
      <div style={sectionLabel}>Final video</div>
      <video
        src={finalUrl}
        controls
        style={{
          width: "100%",
          borderRadius: 10,
          background: "#000",
          marginBottom: "1rem",
        }}
      />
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
          marginBottom: "1rem",
        }}
      >
        ⬇ Download MP4
      </a>

      {/* Prepare CTA */}
      {!havePrepared && !isUploading && (
        <div style={{ marginTop: "1rem" }}>
          <div style={sectionLabel}>YouTube</div>
          <div
            style={{
              color: "#e9e9ec",
              fontSize: "0.95rem",
              marginBottom: "0.85rem",
            }}
          >
            Generate an AI-written title, description, and tags with chapters
            for each subtopic. Preview here, then publish in one click.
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
          {assetsLoaded && (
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
          )}
        </div>
      )}

      {/* Prepared assets preview + publish */}
      {(havePrepared || isUploading) && (
        <>
          <div
            style={{
              display: "flex",
              alignItems: "baseline",
              justifyContent: "space-between",
              gap: "0.5rem",
              marginTop: "1.5rem",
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
                <span style={{ color: "#9ca3af", fontSize: "0.7rem" }}>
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
                <span style={{ ...sectionLabel, marginBottom: 0 }}>
                  Description
                </span>
                <CopyButton text={assets.description} />
              </div>
              <textarea
                readOnly
                value={assets.description}
                style={{
                  width: "100%",
                  minHeight: 160,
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
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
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
                <div
                  style={{
                    flex: 1,
                    minWidth: 200,
                    color: "#fca5a5",
                    fontSize: "0.9rem",
                  }}
                >
                  {status === "failed"
                    ? "Last publish attempt failed."
                    : "Ready to publish to YouTube."}
                  {status === "failed" && assets?.error && (
                    <div
                      style={{
                        color: "#9ca3af",
                        fontSize: "0.78rem",
                        marginTop: 4,
                      }}
                    >
                      {assets.error}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={publish}
                  disabled={publishing}
                  style={{
                    background: publishing
                      ? "rgba(220,38,38,0.4)"
                      : "#dc2626",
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
        </>
      )}
    </div>
  );
}
