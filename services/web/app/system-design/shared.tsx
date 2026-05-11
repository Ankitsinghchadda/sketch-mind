"use client";
import { useState } from "react";

// ─────────────────────────────────────────────────────────────────────────
// Shared module for the /system-design routes:
//   - /system-design          (main submission + live view)
//   - /system-design/[id]     (permalink view of an existing video)
//
// Holds types, constants, and all the chapter / final-video / revision-modal
// components both pages render.
// ─────────────────────────────────────────────────────────────────────────

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

export const SECTION_KINDS = [
  "problem",
  "architecture",
  "possible_solutions",
  "best_solution",
  "tradeoffs",
] as const;
export type SectionKind = (typeof SECTION_KINDS)[number];

export const SECTION_LABELS: Record<SectionKind, string> = {
  problem: "Problem",
  architecture: "Solution Architecture",
  possible_solutions: "Possible Solutions",
  best_solution: "Best Solution",
  tradeoffs: "Tradeoffs",
};

export const STAGE_LABELS: Record<string, string> = {
  pending: "Waiting...",
  starting: "Starting...",
  researching: "Outlining sections...",
  generating: "Generating chapters...",
  scripting: "Writing script...",
  coding: "Generating animation code...",
  narrating: "Writing narration...",
  rendering: "Rendering video...",
  fixing: "Fixing code, retrying...",
  editing: "Applying your feedback...",
  stitching: "Merging final video...",
  completed: "Ready",
  failed: "Failed",
};

export interface SectionState {
  index: number;
  subtopic_title: string;
  stage: string;
  message: string;
  video_url: string | null;
  error: string | null;
  section_kind: SectionKind | null;
}

export interface WsState {
  stage: string;
  topic?: string;
  error: string | null;
  video_type?: string;
  final_video_url?: string | null;
  hook_video_url?: string | null;
  hook_stage?: string | null;
  hook_message?: string | null;
  subtopics: SectionState[];
}

export interface CachedHit {
  status: "cached";
  videos: Array<{
    subtopic_title: string;
    video_url: string;
    subtopic_index: number;
    section_kind?: SectionKind | null;
  }>;
  topic: string;
  final_video_url?: string | null;
  hook_video_url?: string | null;
  session_id?: string;
}

// ─────────────────────────────────────────────────────────────────────────
// Components
// ─────────────────────────────────────────────────────────────────────────

export function FinalVideoCard({
  state,
  sections,
  finalUrl,
}: {
  state: WsState;
  sections: SectionState[];
  finalUrl: string | null;
}) {
  const totalSections = sections.length || 5;
  const readyCount = sections.filter((s) => s.video_url).length;
  const failedCount = sections.filter((s) => s.stage === "failed").length;
  const stage = state.stage;

  let mode: "ready" | "stitching" | "failed" | "generating" | "awaiting_retry";
  if (finalUrl) mode = "ready";
  else if (stage === "stitching" || (stage === "completed" && !finalUrl))
    mode = "stitching";
  else if (stage === "failed") mode = "failed";
  else if (stage === "awaiting_retry") mode = "awaiting_retry";
  else mode = "generating";

  const accent =
    mode === "ready"
      ? "rgba(34,197,94,0.4)"
      : mode === "failed"
        ? "rgba(239,68,68,0.4)"
        : "rgba(168,85,247,0.4)";
  const bg =
    mode === "ready"
      ? "rgba(34,197,94,0.06)"
      : mode === "failed"
        ? "rgba(239,68,68,0.06)"
        : "rgba(168,85,247,0.06)";

  const progressPct =
    mode === "ready"
      ? 100
      : mode === "stitching"
        ? 95
        : mode === "failed"
          ? 100
          : Math.min(90, (readyCount / Math.max(1, totalSections)) * 90);

  return (
    <div
      style={{
        marginBottom: "1.5rem",
        padding: "1.25rem 1.4rem 1.4rem",
        borderRadius: 16,
        background: bg,
        border: `1px solid ${accent}`,
        boxShadow: "0 6px 24px rgba(0,0,0,0.3)",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: "0.85rem",
        }}
      >
        <div
          style={{
            fontSize: "0.7rem",
            color:
              mode === "failed"
                ? "#fca5a5"
                : mode === "ready"
                  ? "#86efac"
                  : "#c4b5fd",
            textTransform: "uppercase",
            letterSpacing: "0.1em",
            fontWeight: 800,
          }}
        >
          Final Video
        </div>
        <div style={{ fontSize: "0.78rem", color: "#9ca3af" }}>{state.topic}</div>
      </div>

      {mode === "ready" && finalUrl && (
        <video
          src={finalUrl}
          controls
          style={{ width: "100%", borderRadius: 10, background: "#000" }}
        />
      )}

      {mode === "stitching" && (
        <FinalPlaceholder
          headline="Merging chapters into one video..."
          sub="All chapters rendered. Server is stitching the final MP4 — this usually takes 10–20 seconds."
          spinner
        />
      )}

      {mode === "awaiting_retry" && (
        <FinalPlaceholder
          headline={`${failedCount} of ${totalSections} chapters failed`}
          sub="Hit Retry on each failed chapter below — the final video will be stitched automatically once every chapter succeeds."
        />
      )}

      {mode === "failed" && (
        <FinalPlaceholder
          headline="Generation failed"
          sub={state.error || "One or more chapters could not be rendered."}
        />
      )}

      {mode === "generating" && (
        <FinalPlaceholder
          headline={
            readyCount === 0
              ? STAGE_LABELS[stage] || "Starting..."
              : `${readyCount} of ${totalSections} chapters ready`
          }
          sub={
            failedCount > 0
              ? `${failedCount} chapter(s) failed; the rest are still rendering.`
              : "All chapters are rendering in parallel — they'll merge into one video automatically."
          }
          spinner
        />
      )}

      <div
        style={{
          marginTop: "1rem",
          height: 6,
          borderRadius: 999,
          background: "rgba(255,255,255,0.06)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            width: `${progressPct}%`,
            height: "100%",
            background:
              mode === "ready"
                ? "linear-gradient(90deg, #22c55e, #4ade80)"
                : mode === "failed"
                  ? "linear-gradient(90deg, #ef4444, #f87171)"
                  : "linear-gradient(90deg, #4f46e5, #a855f7)",
            transition: "width 0.4s ease",
          }}
        />
      </div>
    </div>
  );
}

export function FinalPlaceholder({
  headline,
  sub,
  spinner,
}: {
  headline: string;
  sub: string;
  spinner?: boolean;
}) {
  return (
    <div
      style={{
        aspectRatio: "16/9",
        borderRadius: 10,
        background:
          "repeating-linear-gradient(135deg, rgba(255,255,255,0.025) 0 12px, transparent 12px 24px), #0d0d12",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: "0.6rem",
        padding: "1.5rem",
        textAlign: "center",
      }}
    >
      {spinner && (
        <div style={{ display: "flex", gap: 6 }}>
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              style={{
                width: 8,
                height: 8,
                borderRadius: "50%",
                background: "#a78bfa",
                animation: `dotBounce 1.2s ease-in-out ${i * 0.15}s infinite`,
              }}
            />
          ))}
          <style>{`
            @keyframes dotBounce {
              0%, 100% { transform: translateY(0); opacity: 0.5; }
              50% { transform: translateY(-6px); opacity: 1; }
            }
          `}</style>
        </div>
      )}
      <div style={{ fontSize: "1.05rem", fontWeight: 600, color: "#e9e9ec" }}>
        {headline}
      </div>
      <div style={{ fontSize: "0.85rem", color: "#9ca3af", maxWidth: 480 }}>
        {sub}
      </div>
    </div>
  );
}

export function SectionRow({
  section,
  onRevise,
  onRetry,
}: {
  section: SectionState;
  onRevise?: (feedback: string) => Promise<void>;
  onRetry?: () => Promise<void>;
}) {
  const [modalOpen, setModalOpen] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const kindLabel = section.section_kind
    ? SECTION_LABELS[section.section_kind] || section.section_kind
    : `Section ${section.index + 1}`;
  const stage = section.stage || "pending";
  const stageColor =
    stage === "completed"
      ? "#86efac"
      : stage === "failed"
        ? "#fca5a5"
        : "#a5b4fc";

  const canRevise =
    !!onRevise && !!section.video_url && stage === "completed";
  const canRetry = !!onRetry && stage === "failed" && !retrying;

  const handleRetry = async () => {
    if (!onRetry) return;
    setRetrying(true);
    setRetryError(null);
    try {
      await onRetry();
    } catch (e) {
      setRetryError((e as Error).message);
      setRetrying(false);
    }
  };

  return (
    <div
      style={{
        background: "rgba(255,255,255,0.03)",
        border: "1px solid rgba(255,255,255,0.06)",
        borderRadius: 12,
        padding: "1rem 1.25rem",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          gap: "1rem",
          marginBottom: "0.5rem",
        }}
      >
        <div>
          <div
            style={{
              fontSize: "0.7rem",
              color: "#a78bfa",
              textTransform: "uppercase",
              letterSpacing: "0.08em",
              fontWeight: 700,
              marginBottom: "0.2rem",
            }}
          >
            {kindLabel}
          </div>
          <div style={{ fontSize: "1rem", fontWeight: 600 }}>
            {section.subtopic_title}
          </div>
        </div>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.65rem",
            whiteSpace: "nowrap",
          }}
        >
          <span style={{ fontSize: "0.75rem", color: stageColor }}>
            {STAGE_LABELS[stage] || stage}
          </span>
          {canRevise && (
            <button
              onClick={() => setModalOpen(true)}
              style={{
                padding: "0.35rem 0.75rem",
                borderRadius: 8,
                border: "1px solid rgba(168,85,247,0.35)",
                background: "rgba(168,85,247,0.08)",
                color: "#c4b5fd",
                fontSize: "0.75rem",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Revise
            </button>
          )}
          {(canRetry || retrying) && (
            <button
              onClick={handleRetry}
              disabled={retrying}
              style={{
                padding: "0.35rem 0.75rem",
                borderRadius: 8,
                border: "1px solid rgba(239,68,68,0.4)",
                background: "rgba(239,68,68,0.1)",
                color: "#fca5a5",
                fontSize: "0.75rem",
                fontWeight: 600,
                cursor: retrying ? "not-allowed" : "pointer",
                opacity: retrying ? 0.6 : 1,
              }}
            >
              {retrying ? "Retrying..." : "Retry"}
            </button>
          )}
        </div>
      </div>
      {section.error && (
        <div style={{ color: "#fca5a5", fontSize: "0.8rem", marginTop: "0.5rem" }}>
          {section.error}
        </div>
      )}
      {retryError && (
        <div style={{ color: "#fca5a5", fontSize: "0.8rem", marginTop: "0.5rem" }}>
          Retry failed: {retryError}
        </div>
      )}
      {section.video_url && (
        <video
          src={section.video_url}
          controls
          style={{
            width: "100%",
            marginTop: "0.75rem",
            borderRadius: 8,
            background: "#000",
          }}
        />
      )}
      {modalOpen && onRevise && (
        <ReviseModal
          chapterTitle={section.subtopic_title}
          kindLabel={kindLabel}
          onSubmit={async (feedback) => {
            await onRevise(feedback);
            setModalOpen(false);
          }}
          onClose={() => setModalOpen(false)}
        />
      )}
    </div>
  );
}

export function ReviseModal({
  chapterTitle,
  kindLabel,
  onSubmit,
  onClose,
}: {
  chapterTitle: string;
  kindLabel: string;
  onSubmit: (feedback: string) => Promise<void>;
  onClose: () => void;
}) {
  const [feedback, setFeedback] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const trimmed = feedback.trim();
  const tooLong = trimmed.length > 4000;

  const submit = async () => {
    if (!trimmed || tooLong) return;
    setSubmitting(true);
    setError(null);
    try {
      await onSubmit(trimmed);
    } catch (e) {
      setError((e as Error).message);
      setSubmitting(false);
    }
  };

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.65)",
        backdropFilter: "blur(4px)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 150,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: "min(560px, 92vw)",
          maxHeight: "90vh",
          background: "#0d0d12",
          border: "1px solid rgba(168,85,247,0.35)",
          borderRadius: 16,
          padding: "1.5rem 1.6rem",
          display: "flex",
          flexDirection: "column",
          gap: "1rem",
          boxShadow: "0 12px 48px rgba(0,0,0,0.5)",
        }}
      >
        <div>
          <div
            style={{
              fontSize: "0.7rem",
              color: "#a78bfa",
              textTransform: "uppercase",
              letterSpacing: "0.08em",
              fontWeight: 700,
              marginBottom: "0.25rem",
            }}
          >
            Revise · {kindLabel}
          </div>
          <div style={{ fontSize: "1.1rem", fontWeight: 700 }}>
            {chapterTitle}
          </div>
        </div>
        <p
          style={{
            color: "#9ca3af",
            fontSize: "0.85rem",
            margin: 0,
            lineHeight: 1.55,
          }}
        >
          Describe what to change. Visual fixes (&ldquo;the cache label
          overlaps the database&rdquo;, &ldquo;slow this part down&rdquo;,
          &ldquo;make the title smaller&rdquo;) and structural changes
          (&ldquo;swap Postgres for Cassandra&rdquo;, &ldquo;add a CDN
          layer&rdquo;) both work. The chapter will re-render and the
          final video will re-stitch automatically.
        </p>
        <textarea
          value={feedback}
          onChange={(e) => setFeedback(e.target.value)}
          placeholder="e.g. The arrows from the load balancer overlap the app servers. Move the app tier further right and increase the gap."
          autoFocus
          rows={6}
          style={{
            width: "100%",
            padding: "0.85rem 1rem",
            fontSize: "0.95rem",
            lineHeight: 1.5,
            borderRadius: 10,
            border: "1px solid rgba(255,255,255,0.08)",
            background: "rgba(0,0,0,0.4)",
            color: "#fff",
            resize: "vertical",
            outline: "none",
            fontFamily: "inherit",
          }}
        />
        {error && (
          <div
            style={{
              background: "rgba(239,68,68,0.12)",
              border: "1px solid rgba(239,68,68,0.3)",
              borderRadius: 8,
              padding: "0.6rem 0.8rem",
              color: "#fca5a5",
              fontSize: "0.8rem",
            }}
          >
            {error}
          </div>
        )}
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "0.75rem",
          }}
        >
          <span
            style={{
              fontSize: "0.75rem",
              color: tooLong ? "#fca5a5" : "#6b7280",
            }}
          >
            {trimmed.length} / 4000
          </span>
          <div style={{ display: "flex", gap: "0.6rem" }}>
            <button
              onClick={onClose}
              disabled={submitting}
              style={{
                padding: "0.65rem 1.1rem",
                borderRadius: 10,
                border: "1px solid rgba(255,255,255,0.08)",
                background: "transparent",
                color: "#9ca3af",
                fontSize: "0.85rem",
                cursor: submitting ? "not-allowed" : "pointer",
              }}
            >
              Cancel
            </button>
            <button
              onClick={submit}
              disabled={submitting || !trimmed || tooLong}
              style={{
                padding: "0.65rem 1.2rem",
                borderRadius: 10,
                border: "none",
                background:
                  submitting || !trimmed || tooLong
                    ? "rgba(255,255,255,0.08)"
                    : "linear-gradient(135deg, #4f46e5, #a855f7)",
                color: "#fff",
                fontSize: "0.85rem",
                fontWeight: 600,
                cursor:
                  submitting || !trimmed || tooLong ? "not-allowed" : "pointer",
              }}
            >
              {submitting ? "Submitting..." : "Apply Revision"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

export function CachedView({ data }: { data: CachedHit }) {
  const ordered = [...data.videos].sort(
    (a, b) => a.subtopic_index - b.subtopic_index,
  );
  return (
    <>
      <div
        style={{
          fontSize: "0.8rem",
          color: "#86efac",
          marginBottom: "1rem",
        }}
      >
        Cached result for &ldquo;{data.topic}&rdquo;.
      </div>
      {data.hook_video_url && (
        <div style={{ marginBottom: "1.25rem" }}>
          <div
            style={{
              fontSize: "0.7rem",
              color: "#fde68a",
              textTransform: "uppercase",
              letterSpacing: "0.08em",
              fontWeight: 700,
              marginBottom: "0.4rem",
            }}
          >
            ▶ Hook
          </div>
          <video
            src={data.hook_video_url}
            controls
            style={{ width: "100%", borderRadius: 12, background: "#000" }}
          />
        </div>
      )}
      {data.final_video_url && (
        <div style={{ marginBottom: "2rem" }}>
          <video
            src={data.final_video_url}
            controls
            style={{ width: "100%", borderRadius: 12, background: "#000" }}
          />
        </div>
      )}
      <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
        {ordered.map((v) => {
          const kindLabel = v.section_kind
            ? SECTION_LABELS[v.section_kind] || v.section_kind
            : `Section ${v.subtopic_index + 1}`;
          return (
            <div
              key={v.subtopic_index}
              style={{
                background: "rgba(255,255,255,0.03)",
                border: "1px solid rgba(255,255,255,0.06)",
                borderRadius: 12,
                padding: "1rem 1.25rem",
              }}
            >
              <div
                style={{
                  fontSize: "0.7rem",
                  color: "#a78bfa",
                  textTransform: "uppercase",
                  letterSpacing: "0.08em",
                  fontWeight: 700,
                  marginBottom: "0.2rem",
                }}
              >
                {kindLabel}
              </div>
              <div style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                {v.subtopic_title}
              </div>
              <video
                src={v.video_url}
                controls
                style={{ width: "100%", borderRadius: 8, background: "#000" }}
              />
            </div>
          );
        })}
      </div>
    </>
  );
}

// ─────────────────────────────────────────────────────────────────────────
// API helpers
// ─────────────────────────────────────────────────────────────────────────

export async function reviseChapter(
  sessionId: string,
  index: number,
  feedback: string,
): Promise<void> {
  const res = await fetch(
    `${API_URL}/api/system-design/${sessionId}/chapters/${index}/revise`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ feedback }),
    },
  );
  if (!res.ok) {
    const body = await res.text();
    throw new Error(body || `HTTP ${res.status}`);
  }
}

export async function retryChapter(
  sessionId: string,
  index: number,
): Promise<void> {
  const res = await fetch(
    `${API_URL}/api/system-design/${sessionId}/chapters/${index}/retry`,
    { method: "POST" },
  );
  if (!res.ok) {
    const body = await res.text();
    throw new Error(body || `HTTP ${res.status}`);
  }
}
