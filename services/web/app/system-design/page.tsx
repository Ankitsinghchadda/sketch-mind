"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import HookPlayer from "../components/HookPlayer";
import { useAuth } from "../auth-context";
import {
  API_URL,
  CachedView,
  FinalVideoCard,
  SectionRow,
  retryChapter,
  reviseChapter,
  type CachedHit,
  type SectionState,
  type WsState,
} from "./shared";

const EXAMPLE_TOPICS = [
  "Design a URL Shortener",
  "Design Twitter",
  "Design WhatsApp",
  "Design a Rate Limiter",
  "Design a Distributed Cache",
  "Design a Web Crawler",
];

interface ProcessingHit {
  status: "processing";
  session_id: string;
}

type SubmitResp = CachedHit | ProcessingHit;

export default function SystemDesignPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();
  const [topic, setTopic] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [state, setState] = useState<WsState | null>(null);
  const [cached, setCached] = useState<CachedHit | null>(null);
  const [wsEpoch, setWsEpoch] = useState(0);
  const wsRef = useRef<WebSocket | null>(null);

  // System-design is admin-only. Bounce non-admins back to the home
  // page once auth has resolved (don't redirect during auth-loading
  // because `user` is transiently null while the JWT is being verified).
  useEffect(() => {
    if (!authLoading && !user?.is_admin) router.replace("/");
  }, [authLoading, user?.is_admin, router]);

  useEffect(() => {
    if (!sessionId) return;
    const wsUrl = API_URL.replace(/^http/, "ws") + `/ws/status/${sessionId}`;
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.stage === "unknown") {
          setError("Session not found");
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
    // wsEpoch in deps so a chapter retry can re-open the socket after the
    // server closed it on a previous terminal state.
  }, [sessionId, wsEpoch]);

  const submit = async () => {
    const t = topic.trim();
    if (!t) return;
    setSubmitting(true);
    setError(null);
    setState(null);
    setCached(null);
    setSessionId(null);
    try {
      const res = await fetch(`${API_URL}/api/system-design`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic: t }),
      });
      if (!res.ok) {
        const body = await res.text();
        throw new Error(body || `HTTP ${res.status}`);
      }
      const data: SubmitResp = await res.json();
      if (data.status === "cached") {
        setCached(data);
      } else {
        setSessionId(data.session_id);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  // POST feedback for a single chapter. The same WebSocket the page is
  // already listening on reflects the chapter restaging through
  // editing → coding → narrating → rendering → completed, with the parent
  // flipping back to stitching while compose re-runs.
  const revise = async (index: number, feedback: string) => {
    if (!sessionId) throw new Error("no session");
    await reviseChapter(sessionId, index, feedback);
  };

  const retry = async (index: number) => {
    if (!sessionId) throw new Error("no session");
    await retryChapter(sessionId, index);
    // Server flipped the parent back to processing; re-open the WS so the
    // user sees the chapter re-staging through pending → coding → ... .
    setWsEpoch((e) => e + 1);
  };

  const sections: SectionState[] =
    state?.subtopics
      ?.slice()
      .sort((a, b) => a.index - b.index) ?? [];

  const finalUrl = state?.final_video_url ?? cached?.final_video_url ?? null;
  const isCompleted = state?.stage === "completed" || !!cached;
  const isFailed = state?.stage === "failed";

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
          href="/app"
          style={{ color: "#a5b4fc", textDecoration: "none", fontSize: "0.9rem" }}
        >
          &larr; Back
        </a>

        <h1
          style={{
            fontSize: "2.4rem",
            margin: "0.75rem 0 0.25rem",
            letterSpacing: "-0.02em",
          }}
        >
          System Design Videos
        </h1>
        <p style={{ color: "#9ca3af", fontSize: "0.95rem", marginBottom: "2rem" }}>
          Long-form architecture explainers. Each topic is split into Problem &rarr;
          Architecture &rarr; Possible Solutions &rarr; Best Solution &rarr; Tradeoffs.
          All five sections render in parallel and stitch into one video.
        </p>

        <div
          style={{
            background: "rgba(255,255,255,0.03)",
            border: "1px solid rgba(255,255,255,0.06)",
            borderRadius: 14,
            padding: "1.5rem",
            marginBottom: "2rem",
          }}
        >
          <div style={{ display: "flex", gap: "0.75rem" }}>
            <input
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="e.g. Design a URL Shortener"
              onKeyDown={(e) => {
                if (e.key === "Enter") submit();
              }}
              style={{
                flex: 1,
                padding: "0.85rem 1rem",
                fontSize: "1rem",
                borderRadius: 10,
                border: "1px solid rgba(255,255,255,0.08)",
                background: "rgba(0,0,0,0.4)",
                color: "#fff",
                outline: "none",
              }}
            />
            <button
              onClick={submit}
              disabled={submitting || !topic.trim()}
              style={{
                padding: "0.85rem 1.4rem",
                borderRadius: 10,
                border: "none",
                background:
                  submitting || !topic.trim()
                    ? "rgba(255,255,255,0.06)"
                    : "linear-gradient(135deg, #4f46e5, #a855f7)",
                color: "#fff",
                fontWeight: 600,
                cursor: submitting || !topic.trim() ? "not-allowed" : "pointer",
              }}
            >
              {submitting ? "Submitting..." : "Generate"}
            </button>
          </div>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "0.5rem",
              marginTop: "1rem",
            }}
          >
            {EXAMPLE_TOPICS.map((ex) => (
              <button
                key={ex}
                onClick={() => setTopic(ex)}
                style={{
                  padding: "0.4rem 0.8rem",
                  borderRadius: 8,
                  border: "1px solid rgba(255,255,255,0.08)",
                  background: "transparent",
                  color: "#cbd5e1",
                  fontSize: "0.8rem",
                  cursor: "pointer",
                }}
              >
                {ex}
              </button>
            ))}
          </div>
        </div>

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

        {cached && <CachedView data={cached} />}

        {state && (
          <>
            {sessionId && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.6rem",
                  fontSize: "0.78rem",
                  color: "#9ca3af",
                  marginBottom: "1rem",
                }}
              >
                <span
                  style={{
                    textTransform: "uppercase",
                    letterSpacing: "0.08em",
                    fontWeight: 700,
                    color: "#a78bfa",
                    fontSize: "0.65rem",
                  }}
                >
                  Permalink
                </span>
                <a
                  href={`/system-design/${sessionId}`}
                  style={{
                    color: "#c4b5fd",
                    textDecoration: "none",
                    fontFamily: "monospace",
                  }}
                >
                  /system-design/{sessionId}
                </a>
                <span style={{ color: "#6b7280" }}>
                  · bookmark to come back and revise later
                </span>
              </div>
            )}

            {(state.hook_video_url || state.hook_stage) && (
              <HookPlayer
                hookVideoUrl={state.hook_video_url}
                hookStage={state.hook_stage}
                hookMessage={state.hook_message}
              />
            )}

            <FinalVideoCard state={state} sections={sections} finalUrl={finalUrl} />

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
              <span style={{ textTransform: "uppercase", letterSpacing: "0.08em", fontWeight: 700, color: "#a78bfa", fontSize: "0.7rem" }}>
                Chapters
              </span>
              <span style={{ flex: 1, borderBottom: "1px solid rgba(255,255,255,0.08)" }} />
              <span>{sections.filter((s) => s.video_url).length} / {sections.length || 5} ready</span>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
              {sections.length === 0 && (
                <div style={{ color: "#9ca3af", fontSize: "0.9rem" }}>
                  Outlining chapters...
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
      </div>
    </main>
  );
}
