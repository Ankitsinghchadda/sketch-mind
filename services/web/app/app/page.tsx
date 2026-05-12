"use client";
import { useState, useEffect, useCallback, useRef } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "../auth-context";
import HomeYouTubePanel from "../components/HomeYouTubePanel";
import HookPlayer, { HookPlayerHandle } from "../components/HookPlayer";
import WaitlistCTA from "../components/WaitlistCTA";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface SubtopicState {
  subtopic_title: string;
  index: number;
  stage: string;
  message?: string;
  video_url: string | null;
  error?: string | null;
}

interface WsState {
  stage: string;
  subtopics?: SubtopicState[];
  videos?: SubtopicState[];
  error?: string;
  hook_video_url?: string | null;
  hook_stage?: string | null;
  hook_message?: string | null;
}

interface VideoEntry {
  subtopic_title: string;
  video_url: string;
  subtopic_index: number;
  index?: number;
}

interface HistoryEntry {
  id: string;
  topic: string;
  session_id: string | null;
  status: string;
  created_at: string;
  videos: VideoEntry[];
}

interface BgGeneration {
  topic: string;
  status: string;
  subtopics: SubtopicState[];
  error: string | null;
  sessionId: string | null;
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

const STAGE_LABELS: Record<string, string> = {
  pending: "Waiting...",
  starting: "Starting...",
  researching: "Researching topic...",
  scripting: "Writing script...",
  coding: "Generating animation code...",
  rendering: "Rendering video...",
  fixing: "Rendering video...",
  generating: "Generating videos...",
  completed: "Done!",
  failed: "Failed",
};

const FUN_FACTS = [
  "Honey never spoils. Archaeologists found 3,000-year-old honey in Egyptian tombs that was still edible.",
  "Octopuses have three hearts and blue blood. Two pump blood to the gills, one to the rest of the body.",
  "A day on Venus is longer than a year on Venus. It takes 243 Earth days to rotate but only 225 to orbit the Sun.",
  "Bananas are berries, but strawberries aren't. Botanically, berries come from a single ovary.",
  "The inventor of the Pringles can is buried in one. Fredric Baur's ashes were placed in a Pringles can.",
  "There are more possible chess games than atoms in the observable universe. The Shannon number is about 10^120.",
  "Cleopatra lived closer in time to the Moon landing than to the construction of the Great Pyramid.",
  'A group of flamingos is called a "flamboyance." They\'re pink because of the shrimp they eat.',
  "Light from the Sun takes about 8 minutes and 20 seconds to reach Earth.",
  "The total weight of all ants on Earth roughly equals the total weight of all humans.",
  'Water can boil and freeze at the same time. It\'s called the "triple point."',
  "An average cumulus cloud weighs about 1.1 million pounds.",
  "The shortest war in history lasted 38 minutes - between Britain and Zanzibar in 1896.",
  "Your brain uses about 20% of your body's total energy, despite being only 2% of your mass.",
  "There are more stars in the universe than grains of sand on all of Earth's beaches.",
];

const PIPELINE_STEPS = [
  { key: "researching", label: "Researching", icon: "1" },
  { key: "scripting", label: "Scripting & Coding", icon: "2" },
  { key: "rendering", label: "Rendering", icon: "3" },
];

const EXAMPLE_TOPICS = [
  "Linear Algebra",
  "Binary Search",
  "Calculus",
  "Bubble Sort Vs Quick Sort",
  "Probability and Statistics",
  "Recursion in programming",
];

// ---------------------------------------------------------------------------
// Utility functions
// ---------------------------------------------------------------------------

function getPipelineStepIndex(stage: string): number {
  if (["researching", "starting", "pending", "Submitting..."].includes(stage)) return 0;
  if (["scripting", "coding", "fixing"].includes(stage)) return 1;
  if (["rendering", "generating"].includes(stage)) return 2;
  return 0;
}

// ---------------------------------------------------------------------------
// Shared components
// ---------------------------------------------------------------------------

function Spinner({ size = 28 }: { size?: number }) {
  const dotSize = Math.max(4, size / 5);
  return (
    <div style={{ display: "flex", alignItems: "center", gap: dotSize * 0.8 }}>
      {[0, 1, 2].map((i) => (
        <div
          key={i}
          style={{
            width: dotSize,
            height: dotSize,
            borderRadius: "50%",
            background: "#818cf8",
            animation: `dotBounce 1.2s ease-in-out ${i * 0.15}s infinite`,
          }}
        />
      ))}
    </div>
  );
}

function FactCard() {
  const [factIndex, setFactIndex] = useState(() =>
    Math.floor(Math.random() * FUN_FACTS.length),
  );
  const [visible, setVisible] = useState(true);

  useEffect(() => {
    const interval = setInterval(() => {
      setVisible(false);
      setTimeout(() => {
        setFactIndex((prev) => (prev + 1) % FUN_FACTS.length);
        setVisible(true);
      }, 400);
    }, 6000);
    return () => clearInterval(interval);
  }, []);

  return (
    <div
      style={{
        background: "rgba(79,70,229,0.08)",
        border: "1px solid rgba(79,70,229,0.15)",
        borderRadius: 14,
        padding: "1.25rem 1.5rem",
        maxWidth: 500,
        margin: "0 auto",
        minHeight: 80,
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        transition: "opacity 0.4s ease",
        opacity: visible ? 1 : 0,
      }}
    >
      <div
        style={{
          fontSize: "0.7rem",
          fontWeight: 700,
          color: "#a78bfa",
          textTransform: "uppercase",
          letterSpacing: "0.08em",
          marginBottom: "0.5rem",
        }}
      >
        Did you know?
      </div>
      <p style={{ color: "#c4b5fd", fontSize: "0.9rem", lineHeight: 1.5, margin: 0 }}>
        {FUN_FACTS[factIndex]}
      </p>
    </div>
  );
}

function LoadingExperience({ stage }: { stage: string }) {
  const activeStep = getPipelineStepIndex(stage);

  return (
    <div className="sm-loading-experience" style={{ textAlign: "center", padding: "2rem 0" }}>
      <div
        className="sm-pipeline-row"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: "0.5rem",
          marginBottom: "2rem",
        }}
      >
        {PIPELINE_STEPS.map((step, i) => {
          const isDone = i < activeStep;
          const isActive = i === activeStep;
          return (
            <div key={step.key} style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
              <div
                className="sm-pipeline-pill"
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  padding: "0.5rem 1rem",
                  borderRadius: 10,
                  background: isActive
                    ? "rgba(79,70,229,0.15)"
                    : isDone
                      ? "rgba(34,197,94,0.1)"
                      : "rgba(255,255,255,0.03)",
                  border: `1px solid ${
                    isActive
                      ? "rgba(79,70,229,0.3)"
                      : isDone
                        ? "rgba(34,197,94,0.2)"
                        : "rgba(255,255,255,0.06)"
                  }`,
                  transition: "all 0.4s ease",
                  ...(isActive ? { boxShadow: "0 0 20px rgba(79,70,229,0.15)" } : {}),
                }}
              >
                <div
                  style={{
                    width: 22,
                    height: 22,
                    borderRadius: "50%",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: "0.7rem",
                    fontWeight: 700,
                    background: isDone
                      ? "rgba(34,197,94,0.3)"
                      : isActive
                        ? "rgba(79,70,229,0.3)"
                        : "rgba(255,255,255,0.06)",
                    color: isDone ? "#4ade80" : isActive ? "#a5b4fc" : "#555",
                    transition: "all 0.4s ease",
                  }}
                >
                  {isDone ? "\u2713" : step.icon}
                </div>
                <span
                  className="sm-pipeline-label"
                  style={{
                    fontSize: "0.8rem",
                    fontWeight: isActive ? 600 : 400,
                    color: isDone ? "#4ade80" : isActive ? "#a5b4fc" : "#555",
                    transition: "color 0.4s ease",
                  }}
                >
                  {step.label}
                </span>
                {isActive && (
                  <div
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: "50%",
                      background: "#818cf8",
                      animation: "pulse 1.5s ease-in-out infinite",
                    }}
                  />
                )}
              </div>
              {i < PIPELINE_STEPS.length - 1 && (
                <div
                  className="sm-pipeline-connector"
                  style={{
                    width: 24,
                    height: 2,
                    background: isDone ? "rgba(34,197,94,0.3)" : "rgba(255,255,255,0.08)",
                    borderRadius: 1,
                    transition: "background 0.4s ease",
                  }}
                />
              )}
            </div>
          );
        })}
      </div>

      <p style={{ color: "#a5b4fc", fontSize: "0.9rem", marginBottom: "1.5rem" }}>
        {STAGE_LABELS[stage] || stage}
      </p>

      <FactCard />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page component
// ---------------------------------------------------------------------------

export default function Home() {
  const router = useRouter();
  const { user, token, loading: authLoading, logout } = useAuth();

  const [topic, setTopic] = useState("");
  const [mode, setMode] = useState<"educational" | "shorts">("educational");
  const [status, setStatus] = useState<string | null>(null);
  const [subtopics, setSubtopics] = useState<SubtopicState[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [viewingHistory, setViewingHistory] = useState(false);
  // Opening hook (best-effort; may be null if generation failed/skipped)
  const [hookVideoUrl, setHookVideoUrl] = useState<string | null>(null);
  const [hookStage, setHookStage] = useState<string | null>(null);
  const [hookMessage, setHookMessage] = useState<string | null>(null);
  // Per-user lifetime quota (educational mode). Admins return unlimited=true.
  const [quota, setQuota] = useState<{
    is_admin: boolean;
    unlimited: boolean;
    educational_used: number;
    educational_limit: number;
  } | null>(null);

  const viewingHistoryRef = useRef(false);
  const bgGen = useRef<BgGeneration | null>(null);
  // Refs to the first subtopic <video> and the HookPlayer so hook end can
  // auto-advance into the main video without the user touching anything.
  const firstSubtopicVideoRef = useRef<HTMLVideoElement | null>(null);
  const hookPlayerRef = useRef<HookPlayerHandle | null>(null);

  useEffect(() => {
    viewingHistoryRef.current = viewingHistory;
  }, [viewingHistory]);

  // Sign-in required for the entire app. Send unauthenticated visitors to
  // the public landing page — they can choose to sign in from there.
  useEffect(() => {
    if (!authLoading && !user) router.replace("/");
  }, [authLoading, user, router]);

  // Shorts is admin-only; if a non-admin lands here with mode="shorts" in
  // state (e.g. they were an admin, then got demoted, then logged out and
  // back in) snap them back to educational so the UI can't get stuck.
  useEffect(() => {
    if (mode === "shorts" && !user?.is_admin) setMode("educational");
  }, [mode, user?.is_admin]);

  // Authed non-admin users have a lifetime cap on fresh educational
  // generations. Admin / unloaded-quota return false.
  const educationalQuotaExhausted = !!(
    quota &&
    !quota.unlimited &&
    quota.educational_used >= quota.educational_limit
  );

  // --- Data fetching ---

  const fetchHistory = useCallback(async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/history`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setHistory(await res.json());
    } catch (err) {
      console.error("Failed to fetch history:", err);
    }
  }, [token]);

  const fetchQuota = useCallback(async () => {
    if (!token) {
      setQuota(null);
      return;
    }
    try {
      const res = await fetch(`${API_URL}/api/quota`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setQuota(await res.json());
    } catch (err) {
      console.error("Failed to fetch quota:", err);
    }
  }, [token]);

  useEffect(() => {
    fetchQuota();
  }, [fetchQuota]);

  useEffect(() => {
    if (user) {
      fetchHistory();
    } else {
      setSubtopics([]);
      setStatus(null);
      setError(null);
      setTopic("");
      setSessionId(null);
      setSelected(new Set());
      setHistory([]);
      setShowHistory(false);
      setLoading(false);
      setHookVideoUrl(null);
      setHookStage(null);
      setHookMessage(null);
    }
  }, [user, fetchHistory]);

  // Lock body scroll while the mobile history drawer is open so the page
  // behind doesn't scroll when the user swipes inside the drawer.
  useEffect(() => {
    if (!showHistory) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [showHistory]);

  // --- History actions ---

  async function deleteHistoryEntry(id: string) {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/history/${id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setHistory((prev) => prev.filter((h) => h.id !== id));
    } catch (err) {
      console.error("Failed to delete history entry:", err);
    }
  }

  async function clearAllHistory() {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/history`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setHistory([]);
    } catch (err) {
      console.error("Failed to clear history:", err);
    }
  }

  // --- Generation pipeline ---

  async function handleGenerate() {
    if (!topic.trim() || loading) return;
    // Belt-and-suspenders: backend also returns 429, but bailing here
    // saves a network round-trip and avoids a transient error flash.
    if (educationalQuotaExhausted && mode !== "shorts") {
      setError(
        `You've used all ${quota?.educational_limit} of your free educational generations.`,
      );
      return;
    }

    setViewingHistory(false);
    setLoading(true);
    setStatus("Submitting...");
    setSubtopics([]);
    setSessionId(null);
    setSelected(new Set());
    setError(null);
    setHookVideoUrl(null);
    setHookStage(null);
    setHookMessage(null);
    bgGen.current = { topic, status: "Submitting...", subtopics: [], error: null, sessionId: null };

    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (token) headers["Authorization"] = `Bearer ${token}`;

      const endpoint =
        mode === "shorts" ? "/api/generate-shorts" : "/api/generate";
      const body: Record<string, string | boolean> = { topic };
      const res = await fetch(`${API_URL}${endpoint}`, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
      });
      // 429 = lifetime quota exhausted on the backend. Surface the
      // server's message verbatim and refresh the quota indicator so
      // the disabled state syncs.
      if (res.status === 429) {
        const data = await res.json().catch(() => ({}));
        setError(data.detail || "You've used your free generations.");
        setStatus(null);
        setLoading(false);
        bgGen.current = null;
        fetchQuota();
        return;
      }
      const data = await res.json();

      if (data.status === "cached") {
        setSubtopics(
          (data.videos || []).map((v: VideoEntry, i: number) => ({
            ...v,
            index: v.subtopic_index ?? v.index ?? i,
            stage: "completed",
          })),
        );
        if (data.session_id) setSessionId(data.session_id);
        if (data.hook_video_url !== undefined) {
          setHookVideoUrl(data.hook_video_url);
          setHookStage(data.hook_video_url ? "completed" : null);
        }
        setStatus("Found cached videos!");
        setLoading(false);
        bgGen.current = null;
        fetchHistory();
        return;
      }

      if (data.session_id) {
        setSessionId(data.session_id);
        if (bgGen.current) bgGen.current.sessionId = data.session_id;
        pollStatus(data.session_id);
      } else {
        setError("Unexpected response");
        setLoading(false);
        bgGen.current = null;
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Generation failed");
      setLoading(false);
      bgGen.current = null;
    }
  }

  function pollStatus(sessionId: string) {
    let retries = 0;
    let done = false;
    const MAX_RETRIES = 5;

    function connect() {
      const wsUrl = API_URL.replace(/^http/, "ws") + `/ws/status/${sessionId}`;
      const ws = new WebSocket(wsUrl);

      ws.onmessage = (event) => {
        retries = 0; // reset on successful message
        const state: WsState = JSON.parse(event.data);

        if (bgGen.current) {
          bgGen.current.status = state.stage;
          if (state.subtopics?.length) bgGen.current.subtopics = [...state.subtopics];
          if (state.error) bgGen.current.error = state.error;
        }

        if (!viewingHistoryRef.current) {
          setStatus(state.stage);
          if (state.subtopics?.length) setSubtopics([...state.subtopics]);
          if (state.hook_video_url !== undefined) {
            setHookVideoUrl(state.hook_video_url);
          }
          if (state.hook_stage !== undefined) setHookStage(state.hook_stage);
          if (state.hook_message !== undefined) setHookMessage(state.hook_message);
        }

        if (state.stage === "completed") {
          done = true;
          setLoading(false);
          ws.close();
          fetchHistory();
          fetchQuota();
          if (viewingHistoryRef.current) restoreGeneration();
          bgGen.current = null;
        } else if (state.stage === "failed") {
          done = true;
          if (!viewingHistoryRef.current) setError(state.error || "Generation failed");
          setLoading(false);
          ws.close();
          bgGen.current = null;
          fetchHistory();
          // Failed generations still inserted a videos row, so they DID
          // consume quota — refresh the indicator either way.
          fetchQuota();
        }
      };

      ws.onclose = () => {
        if (done) return; // terminal state received — don't reconnect
        if (retries < MAX_RETRIES) {
          const delay = Math.min(1000 * 2 ** retries, 8000);
          retries++;
          setTimeout(connect, delay);
        } else {
          if (!viewingHistoryRef.current) setError("Connection lost — please refresh");
          setLoading(false);
          bgGen.current = null;
        }
      };

      ws.onerror = () => {
        ws.close(); // triggers onclose → reconnect
      };
    }

    connect();
  }

  // --- Navigation helpers ---

  function restoreGeneration() {
    if (bgGen.current) {
      setTopic(bgGen.current.topic);
      setStatus(bgGen.current.status);
      setSubtopics([...bgGen.current.subtopics]);
      setError(bgGen.current.error);
      setSessionId(bgGen.current.sessionId);
      setSelected(new Set());
    }
    setViewingHistory(false);
  }

  function loadFromHistory(entry: HistoryEntry) {
    if (loading && bgGen.current) setViewingHistory(true);
    setTopic(entry.topic);
    setSessionId(entry.session_id);
    setSelected(new Set());
    // History payload doesn't carry hook fields; reset and let the WS
    // poll repopulate if the entry's session is still live, otherwise the
    // user just doesn't see a hook for that historical generation.
    setHookVideoUrl(null);
    setHookStage(null);
    setHookMessage(null);
    if (entry.videos.length > 0) {
      setSubtopics(
        entry.videos.map((v, i) => ({
          subtopic_title: v.subtopic_title,
          index: v.subtopic_index ?? i,
          stage: "completed",
          video_url: v.video_url,
        })),
      );
      setStatus("completed");
      setError(null);
    }
    setShowHistory(false);
  }

  // --- Derived state ---

  const succeededVideos = subtopics.filter((s) => s.video_url);
  const failedCount = subtopics.filter((s) => s.stage === "failed").length;
  const isRendering = loading && subtopics.some((s) => s.stage !== "completed" && s.stage !== "failed");

  // --- Auth loading screen ---

  // While auth is resolving — or while the redirect-to-login effect is in
  // flight for an unauthenticated user — show a spinner so the page doesn't
  // flash unauthenticated UI before bouncing.
  if (authLoading || !user) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "#050510",
        }}
      >
        <Spinner size={32} />
      </div>
    );
  }

  // --- Main render ---

  return (
    <div style={{ minHeight: "100vh", background: "#050510", position: "relative", overflow: "hidden" }}>
      {/* Dot grid overlay — subtle, fades out toward edges */}
      <div
        aria-hidden
        style={{
          position: "fixed",
          inset: 0,
          backgroundImage:
            "radial-gradient(rgba(167,139,250,0.10) 1px, transparent 1px)",
          backgroundSize: "26px 26px",
          maskImage:
            "radial-gradient(ellipse 80% 60% at 50% 30%, #000 30%, transparent 90%)",
          WebkitMaskImage:
            "radial-gradient(ellipse 80% 60% at 50% 30%, #000 30%, transparent 90%)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />
      {/* Background orbs — slowly drift for ambient motion */}
      <div
        aria-hidden
        style={{
          position: "fixed",
          top: "-8%",
          left: "50%",
          transform: "translateX(-50%)",
          width: 1100,
          height: 700,
          borderRadius: "50%",
          background:
            "radial-gradient(ellipse, rgba(124,58,237,0.22) 0%, rgba(79,70,229,0.10) 35%, transparent 70%)",
          filter: "blur(70px)",
          pointerEvents: "none",
          animation: "sm-drift-a 18s ease-in-out infinite",
          zIndex: 0,
        }}
      />
      <div
        aria-hidden
        style={{
          position: "fixed",
          top: "30%",
          right: "-10%",
          width: 600,
          height: 600,
          borderRadius: "50%",
          background: "radial-gradient(circle, rgba(168,85,247,0.16) 0%, transparent 70%)",
          filter: "blur(80px)",
          pointerEvents: "none",
          animation: "sm-drift-b 22s ease-in-out infinite",
          zIndex: 0,
        }}
      />
      <div
        aria-hidden
        style={{
          position: "fixed",
          bottom: "-5%",
          left: "-8%",
          width: 540,
          height: 540,
          borderRadius: "50%",
          background: "radial-gradient(circle, rgba(56,189,248,0.10) 0%, transparent 70%)",
          filter: "blur(70px)",
          pointerEvents: "none",
          animation: "sm-drift-c 26s ease-in-out infinite",
          zIndex: 0,
        }}
      />

      {/* Nav bar */}
      <nav
        className="sm-app-nav"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "1rem 2rem",
          borderBottom: "1px solid rgba(255,255,255,0.06)",
          backdropFilter: "blur(12px)",
          position: "sticky",
          top: 0,
          zIndex: 100,
          background: "rgba(5,5,16,0.8)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
          <div
            style={{
              width: 32,
              height: 32,
              borderRadius: 10,
              background: "linear-gradient(135deg, #4f46e5, #a855f7)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "0.9rem",
              fontWeight: 700,
            }}
          >
            S
          </div>
          <span className="sm-app-nav-brand" style={{ fontSize: "1.15rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
            SketchMind
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          {user ? (
            <>
              <a href="/paths" className="sm-paths-glow" aria-label="Learning paths">
                <span className="sm-paths-glow-inner">
                  <svg
                    width={14}
                    height={14}
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={2.2}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden
                  >
                    <circle cx="6" cy="6" r="2" />
                    <circle cx="6" cy="18" r="2" />
                    <circle cx="18" cy="12" r="2" />
                    <path d="M8 6h6a4 4 0 014 4v0a4 4 0 01-4 4H8" />
                  </svg>
                  Paths
                </span>
              </a>
              {user?.is_admin && (
                <>
                  <a
                    href="/system-design"
                    className="sm-app-nav-secondary"
                    style={{
                      padding: "0.45rem 0.9rem",
                      borderRadius: 8,
                      border: "1px solid rgba(255,255,255,0.1)",
                      background: "transparent",
                      color: "#ccc",
                      fontSize: "0.8rem",
                      textDecoration: "none",
                      transition: "all 0.2s",
                    }}
                  >
                    System Design
                  </a>
                  <a
                    href="/admin/waitlist"
                    className="sm-app-nav-secondary"
                    style={{
                      padding: "0.45rem 0.9rem",
                      borderRadius: 8,
                      border: "1px solid rgba(255,255,255,0.1)",
                      background: "transparent",
                      color: "#ccc",
                      fontSize: "0.8rem",
                      textDecoration: "none",
                      transition: "all 0.2s",
                    }}
                  >
                    Waitlist
                  </a>
                </>
              )}
              <button
                onClick={() => setShowHistory(!showHistory)}
                style={{
                  padding: "0.45rem 0.9rem",
                  borderRadius: 8,
                  border: "1px solid rgba(255,255,255,0.1)",
                  background: showHistory ? "rgba(79,70,229,0.2)" : "transparent",
                  color: "#ccc",
                  fontSize: "0.8rem",
                  cursor: "pointer",
                  transition: "all 0.2s",
                }}
              >
                History
              </button>
              <div
                className="sm-app-nav-userpill"
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  padding: "0.35rem 0.75rem",
                  borderRadius: 8,
                  background: "rgba(255,255,255,0.05)",
                }}
              >
                {user.avatar_url ? (
                  <img
                    src={user.avatar_url}
                    alt={user.name}
                    style={{ width: 28, height: 28, borderRadius: "50%" }}
                    referrerPolicy="no-referrer"
                  />
                ) : (
                  <div
                    style={{
                      width: 28,
                      height: 28,
                      borderRadius: "50%",
                      background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      fontSize: "0.75rem",
                      fontWeight: 600,
                    }}
                  >
                    {user.name.charAt(0).toUpperCase()}
                  </div>
                )}
                <span className="sm-app-nav-username" style={{ fontSize: "0.8rem", color: "#ccc" }}>{user.name}</span>
              </div>
              <button
                onClick={logout}
                style={{
                  padding: "0.4rem 0.75rem",
                  borderRadius: 8,
                  border: "1px solid rgba(255,255,255,0.08)",
                  background: "transparent",
                  color: "#888",
                  fontSize: "0.75rem",
                  cursor: "pointer",
                }}
              >
                Logout
              </button>
            </>
          ) : (
            <a
              href="/login"
              style={{
                padding: "0.5rem 1.2rem",
                borderRadius: 10,
                border: "none",
                background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
                color: "#fff",
                fontSize: "0.85rem",
                fontWeight: 600,
                textDecoration: "none",
                boxShadow: "0 2px 12px rgba(79,70,229,0.3)",
              }}
            >
              Sign In
            </a>
          )}
        </div>
      </nav>

      <div style={{ display: "flex", position: "relative", zIndex: 1 }}>
        {/* History sidebar — desktop: inline left rail; mobile: slide-over drawer.
            Backdrop only renders on mobile via CSS (display:none on >720px). */}
        {showHistory && user && (
          <div
            className="sm-history-backdrop"
            onClick={() => setShowHistory(false)}
            aria-hidden
            style={{
              display: "none",
              position: "fixed",
              inset: 0,
              background: "rgba(0,0,0,0.55)",
              backdropFilter: "blur(2px)",
              zIndex: 150,
            }}
          />
        )}
        {showHistory && user && (
          <aside
            className="sm-history-aside"
            style={{
              width: 320,
              minHeight: "calc(100vh - 60px)",
              borderRight: "1px solid rgba(255,255,255,0.06)",
              background: "rgba(10,10,30,0.6)",
              backdropFilter: "blur(12px)",
              padding: "1.5rem 1rem",
              overflowY: "auto",
              flexShrink: 0,
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "1rem",
              }}
            >
              <h3
                style={{
                  fontSize: "0.9rem",
                  color: "#aaa",
                  margin: 0,
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: "0.05em",
                }}
              >
                History
              </h3>
              {history.length > 0 && (
                <button
                  onClick={clearAllHistory}
                  style={{
                    padding: "0.3rem 0.6rem",
                    borderRadius: 6,
                    border: "1px solid rgba(239,68,68,0.2)",
                    background: "transparent",
                    color: "#f87171",
                    fontSize: "0.65rem",
                    cursor: "pointer",
                    transition: "all 0.2s",
                  }}
                >
                  Clear All
                </button>
              )}
            </div>

            {history.length === 0 ? (
              <p style={{ color: "#666", fontSize: "0.85rem" }}>
                No searches yet. Try generating a video!
              </p>
            ) : (
              history.map((h) => (
                <div key={h.id} style={{ position: "relative", marginBottom: "0.5rem" }}>
                  <button
                    onClick={() => loadFromHistory(h)}
                    style={{
                      display: "block",
                      width: "100%",
                      textAlign: "left",
                      padding: "0.75rem 0.85rem",
                      paddingRight: "2rem",
                      borderRadius: 10,
                      border: "1px solid rgba(255,255,255,0.06)",
                      background: "rgba(255,255,255,0.03)",
                      color: "#ddd",
                      cursor: "pointer",
                      transition: "all 0.2s",
                    }}
                  >
                    <div style={{ fontSize: "0.85rem", fontWeight: 500, marginBottom: 4 }}>
                      {h.topic}
                    </div>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: "0.5rem",
                        fontSize: "0.7rem",
                        color: "#888",
                      }}
                    >
                      <span
                        style={{
                          display: "inline-block",
                          width: 6,
                          height: 6,
                          borderRadius: "50%",
                          background:
                            h.status === "completed"
                              ? "#22c55e"
                              : h.status === "failed"
                                ? "#ef4444"
                                : "#f59e0b",
                        }}
                      />
                      <span>
                        {new Date(h.created_at).toLocaleDateString(undefined, {
                          month: "short",
                          day: "numeric",
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </span>
                    </div>
                    {h.videos.length > 0 && (
                      <div style={{ fontSize: "0.7rem", color: "#666", marginTop: 4 }}>
                        {h.videos.length} video{h.videos.length !== 1 ? "s" : ""}
                      </div>
                    )}
                  </button>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      deleteHistoryEntry(h.id);
                    }}
                    title="Delete"
                    style={{
                      position: "absolute",
                      top: 8,
                      right: 6,
                      width: 22,
                      height: 22,
                      borderRadius: 6,
                      border: "none",
                      background: "transparent",
                      color: "#666",
                      fontSize: "0.75rem",
                      cursor: "pointer",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      transition: "all 0.2s",
                    }}
                  >
                    x
                  </button>
                </div>
              ))
            )}
          </aside>
        )}

        {/* Main content */}
        <main className="sm-app-main" style={{ flex: 1, maxWidth: 900, margin: "0 auto", padding: "3rem 1.5rem" }}>
          {/* Dashboard hero — personalized greeting + intent. Skips into a
              compact title once the user has actually started a generation. */}
          <div style={{ textAlign: "center", marginBottom: "2rem", position: "relative" }}>
            {!loading && !subtopics.length && !viewingHistory && mode !== "shorts" ? (
              <>
                {/* Soft radial glow behind the headline */}
                <div
                  aria-hidden
                  style={{
                    position: "absolute",
                    top: -40,
                    left: "50%",
                    transform: "translateX(-50%)",
                    width: 720,
                    height: 360,
                    borderRadius: "50%",
                    background:
                      "radial-gradient(ellipse, rgba(124,58,237,0.18) 0%, rgba(56,189,248,0.06) 45%, transparent 70%)",
                    filter: "blur(40px)",
                    pointerEvents: "none",
                    zIndex: 0,
                  }}
                />
                <div style={{ position: "relative", zIndex: 1 }}>
                  <div
                    style={{
                      fontSize: "0.78rem",
                      fontWeight: 600,
                      letterSpacing: "0.18em",
                      textTransform: "uppercase",
                      color: "#a78bfa",
                      marginBottom: "0.85rem",
                    }}
                  >
                    {user?.name ? `Hi ${user.name.split(" ")[0]} —` : "Welcome —"}
                  </div>
                  <h1
                    className="sm-hero-h1"
                    style={{
                      fontSize: "4rem",
                      fontWeight: 800,
                      lineHeight: 1.02,
                      margin: "0 auto 1rem",
                      maxWidth: 820,
                      letterSpacing: "-0.045em",
                      background:
                        "linear-gradient(135deg, #ffffff 0%, #c4b5fd 40%, #a855f7 100%)",
                      WebkitBackgroundClip: "text",
                      WebkitTextFillColor: "transparent",
                      backgroundClip: "text",
                    }}
                  >
                    Visualize the unknown.
                  </h1>
                  <p
                    className="sm-hero-sub"
                    style={{
                      color: "#9ca3af",
                      fontSize: "1.05rem",
                      lineHeight: 1.6,
                      maxWidth: 520,
                      margin: "0 auto",
                    }}
                  >
                    Drop a topic. An agent pipeline researches, scripts, and
                    animates a narrated explainer in minutes.
                  </p>
                </div>
              </>
            ) : (
              <h1
                style={{
                  fontSize: "2.4rem",
                  fontWeight: 800,
                  marginBottom: "0.5rem",
                  background:
                    "linear-gradient(135deg, #fff 0%, #a5b4fc 50%, #c084fc 100%)",
                  WebkitBackgroundClip: "text",
                  WebkitTextFillColor: "transparent",
                  letterSpacing: "-0.03em",
                }}
              >
                {mode === "shorts"
                  ? "One surprising fact in 60 seconds"
                  : "Learn anything visually"}
              </h1>
            )}
            {(loading || subtopics.length || viewingHistory) && mode !== "shorts" ? null : null}
            {mode === "shorts" && (
              <p style={{ color: "#888", fontSize: "1.05rem", maxWidth: 500, margin: "0 auto" }}>
                Drop a topic — get a vertical 60s Manim short, ready to publish as a YouTube Short.
              </p>
            )}
          </div>

          {/* Waitlist CTA — replaces the dead-end "contact admin" message
              once a non-admin user has exhausted the educational quota. */}
          {educationalQuotaExhausted && quota && mode !== "shorts" && (
            <WaitlistCTA
              source="educational_quota"
              quotaLabel={`${quota.educational_used}/${quota.educational_limit} free educational videos used`}
            />
          )}

          {/* Search input — animated gradient border with breathing halo */}
          <div
            style={{
              position: "relative",
              maxWidth: 720,
              margin: "0 auto 2rem",
            }}
          >
            {/* Soft breathing halo behind the input */}
            <div
              aria-hidden
              className="sm-input-halo"
              style={{
                position: "absolute",
                inset: -22,
                borderRadius: 32,
                background:
                  "radial-gradient(ellipse at 30% 50%, rgba(124,58,237,0.30), transparent 60%), radial-gradient(ellipse at 70% 50%, rgba(56,189,248,0.20), transparent 60%)",
                filter: "blur(28px)",
                pointerEvents: "none",
                zIndex: 0,
              }}
            />
            <div
              className="sm-input-glow"
              style={{
                position: "relative",
                zIndex: 1,
                borderRadius: 20,
                padding: 1.5,
              }}
            >
              {/* Glassy input row */}
              <div
                className="sm-input-row"
                style={{
                  position: "relative",
                  zIndex: 1,
                  display: "flex",
                  gap: "0.5rem",
                  padding: "0.5rem",
                  borderRadius: 18.5,
                  background: "rgba(8,8,22,0.96)",
                  backdropFilter: "blur(18px) saturate(140%)",
                  WebkitBackdropFilter: "blur(18px) saturate(140%)",
                  boxShadow:
                    "inset 0 1px 0 rgba(255,255,255,0.05)",
                }}
              >
              <div
                aria-hidden
                style={{
                  display: "flex",
                  alignItems: "center",
                  paddingLeft: "0.75rem",
                  color: "#a78bfa",
                }}
              >
                <svg
                  width={18}
                  height={18}
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <circle cx="11" cy="11" r="7" />
                  <path d="M21 21l-4.3-4.3" />
                </svg>
              </div>
              <input
                type="text"
                value={topic}
                onChange={(e) => setTopic(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleGenerate()}
                placeholder="What do you want to learn?"
                style={{
                  flex: 1,
                  padding: "0.95rem 0.5rem",
                  borderRadius: 12,
                  border: "none",
                  background: "transparent",
                  color: "#ededed",
                  fontSize: "1rem",
                  outline: "none",
                  boxSizing: "border-box",
                }}
              />
              <button
                onClick={handleGenerate}
                disabled={loading || (educationalQuotaExhausted && mode !== "shorts")}
                style={{
                  padding: "0.85rem 1.5rem",
                  borderRadius: 12,
                  border: "none",
                  background:
                    loading || (educationalQuotaExhausted && mode !== "shorts")
                      ? "rgba(79,70,229,0.3)"
                      : "linear-gradient(135deg, #4f46e5, #a855f7)",
                  color: "#fff",
                  fontSize: "0.9rem",
                  fontWeight: 700,
                  letterSpacing: "0.04em",
                  textTransform: "uppercase",
                  cursor:
                    loading || (educationalQuotaExhausted && mode !== "shorts")
                      ? "not-allowed"
                      : "pointer",
                  transition: "transform 0.15s, filter 0.15s, box-shadow 0.15s",
                  boxShadow:
                    loading || (educationalQuotaExhausted && mode !== "shorts")
                      ? "none"
                      : "0 8px 24px rgba(124,58,237,0.45)",
                  whiteSpace: "nowrap",
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.5rem",
                }}
              >
                {loading ? (
                  "Generating…"
                ) : educationalQuotaExhausted && mode !== "shorts" ? (
                  "Quota reached"
                ) : (
                  <>
                    <span className="sm-btn-label">Initiate</span>
                    <span aria-hidden style={{ fontSize: "1rem", lineHeight: 1 }}>
                      →
                    </span>
                  </>
                )}
              </button>
              </div>
            </div>
          </div>

          {/* Example topic suggestions */}
          {!loading && !subtopics.length && (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                justifyContent: "center",
                alignItems: "center",
                gap: "0.5rem",
                maxWidth: 720,
                margin: "0 auto 2rem",
              }}
            >
              <span
                style={{
                  fontSize: "0.72rem",
                  fontWeight: 700,
                  letterSpacing: "0.14em",
                  textTransform: "uppercase",
                  color: "#6b7280",
                  marginRight: "0.25rem",
                }}
              >
                Try
              </span>
              {EXAMPLE_TOPICS.map((ex) => (
                <button
                  key={ex}
                  onClick={() => setTopic(ex)}
                  className="sm-chip"
                  style={{
                    padding: "0.42rem 0.9rem",
                    borderRadius: 999,
                    border: "1px solid rgba(167,139,250,0.18)",
                    background: "rgba(124,58,237,0.06)",
                    color: "#c4b5fd",
                    fontSize: "0.78rem",
                    fontWeight: 500,
                    cursor: "pointer",
                    transition: "all 0.2s",
                    whiteSpace: "nowrap",
                    backdropFilter: "blur(6px)",
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>
          )}

          {/* Lifetime-quota indicator (educational mode only). Hidden for admins.
              Sits as understated metadata so it doesn't compete with the search. */}
          {quota && !quota.unlimited && mode !== "shorts" && !loading && !subtopics.length && (
            <div
              style={{
                display: "flex",
                justifyContent: "center",
                alignItems: "center",
                gap: "0.5rem",
                marginBottom: "1.5rem",
                fontSize: "0.72rem",
                color: educationalQuotaExhausted ? "#fca5a5" : "#6b7280",
                fontWeight: 500,
                letterSpacing: "0.04em",
              }}
            >
              <span
                aria-hidden
                style={{
                  width: 5,
                  height: 5,
                  borderRadius: "50%",
                  background: educationalQuotaExhausted ? "#fca5a5" : "#a78bfa",
                  opacity: 0.8,
                }}
              />
              {educationalQuotaExhausted
                ? `Lifetime cap reached · ${quota.educational_used}/${quota.educational_limit}`
                : `${quota.educational_used} of ${quota.educational_limit} free generations used`}
            </div>
          )}

          {/* Background generation banner */}
          {viewingHistory && loading && bgGen.current && (
            <button
              onClick={restoreGeneration}
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.75rem",
                width: "100%",
                maxWidth: 650,
                margin: "0 auto 1.5rem",
                padding: "0.75rem 1rem",
                borderRadius: 12,
                border: "1px solid rgba(79,70,229,0.3)",
                background: "rgba(79,70,229,0.1)",
                color: "#a5b4fc",
                fontSize: "0.85rem",
                cursor: "pointer",
                transition: "all 0.2s",
                textAlign: "left",
              }}
            >
              <Spinner size={18} />
              <span style={{ flex: 1 }}>
                Generating <strong>{bgGen.current.topic}</strong> in background...
              </span>
              <span style={{ fontSize: "0.75rem", color: "#818cf8", fontWeight: 600 }}>View</span>
            </button>
          )}

          {/* Loading experience */}
          {loading && !subtopics.length && status && <LoadingExperience stage={status} />}

          {/* Error message */}
          {error && !subtopics.length && (
            <p
              style={{
                color: "#f87171",
                textAlign: "center",
                background: "rgba(248,113,113,0.08)",
                borderRadius: 12,
                padding: "0.75rem",
                border: "1px solid rgba(248,113,113,0.15)",
              }}
            >
              {error}
            </p>
          )}

          {/* Partial success notice */}
          {failedCount > 0 && succeededVideos.length > 0 && (
            <p style={{ color: "#fbbf24", textAlign: "center", marginBottom: "1rem", fontSize: "0.9rem" }}>
              {succeededVideos.length} of {subtopics.length} videos generated successfully.
            </p>
          )}

          {/* Opening hook (best-effort, prepended to the main video for
              YouTube retention). Admin-only feature — non-admins never get
              hook data from the backend, but gate the render too for
              defense-in-depth in case stale state lingers. */}
          {user?.is_admin && (hookVideoUrl || hookStage) && subtopics.length > 0 && (
            <HookPlayer
              ref={hookPlayerRef}
              hookVideoUrl={hookVideoUrl}
              hookStage={hookStage}
              hookMessage={hookMessage}
              vertical={mode === "shorts"}
              onEnded={() => {
                const v = firstSubtopicVideoRef.current;
                if (!v) return;
                v.scrollIntoView({ behavior: "smooth", block: "center" });
                v.play().catch(() => {});
              }}
            />
          )}

          {/* Subtopic cards grid. Shorts use a single centered phone-frame
              card (max 360px) since there's only ever one video. */}
          {subtopics.length > 0 && (
            <div
              className="sm-subtopic-grid"
              style={{
                display: mode === "shorts" ? "flex" : "grid",
                gridTemplateColumns: subtopics.length === 1 ? "1fr" : "1fr 1fr",
                justifyContent: mode === "shorts" ? "center" : undefined,
                gap: "1.25rem",
                marginTop: "1.5rem",
                textAlign: "left",
              }}
            >
              {[...subtopics]
                .sort((a, b) => a.index - b.index)
                .map((s) => {
                  const isSelected = selected.has(s.index);
                  return (
                  <div
                    key={s.index}
                    style={{
                      background: "rgba(15,15,35,0.6)",
                      backdropFilter: "blur(8px)",
                      borderRadius: 16,
                      overflow: "hidden",
                      position: "relative",
                      border: `1px solid ${
                        isSelected
                          ? "rgba(168,85,247,0.55)"
                          : s.stage === "completed"
                            ? "rgba(34,197,94,0.2)"
                            : s.stage === "failed"
                              ? "rgba(239,68,68,0.2)"
                              : "rgba(255,255,255,0.06)"
                      }`,
                      boxShadow: isSelected
                        ? "0 0 0 2px rgba(168,85,247,0.25)"
                        : "none",
                      transition: "border-color 0.3s, box-shadow 0.3s",
                      // Phone-frame cap for shorts so the 9:16 video
                      // renders at a believable mobile size on desktop.
                      maxWidth: mode === "shorts" ? 360 : undefined,
                      width: mode === "shorts" ? "min(360px, 90vw)" : undefined,
                    }}
                  >
                    {/* Per-card selection toggle for the YouTube compose
                        flow. Admin-only — the panel that consumes
                        `selected` (HomeYouTubePanel) returns null for
                        non-admins, so this button has no purpose for them. */}
                    {user?.is_admin && s.video_url && sessionId && mode !== "shorts" && (
                      <button
                        type="button"
                        onClick={() =>
                          setSelected((prev) => {
                            const next = new Set(prev);
                            if (next.has(s.index)) next.delete(s.index);
                            else next.add(s.index);
                            return next;
                          })
                        }
                        aria-pressed={isSelected}
                        title={isSelected ? "Remove from selection" : "Add to selection"}
                        style={{
                          position: "absolute",
                          top: 10,
                          right: 10,
                          zIndex: 2,
                          width: 32,
                          height: 32,
                          borderRadius: 999,
                          border: "1px solid rgba(255,255,255,0.15)",
                          background: isSelected
                            ? "rgba(168,85,247,0.85)"
                            : "rgba(0,0,0,0.55)",
                          color: "#fff",
                          fontSize: "0.95rem",
                          fontWeight: 700,
                          cursor: "pointer",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                          backdropFilter: "blur(4px)",
                        }}
                      >
                        {isSelected ? "✓" : "+"}
                      </button>
                    )}
                    {s.video_url ? (
                      <video
                        ref={s.index === 0 ? firstSubtopicVideoRef : undefined}
                        src={s.video_url}
                        controls
                        style={{
                          width: "100%",
                          display: "block",
                          aspectRatio: mode === "shorts" ? "9 / 16" : undefined,
                          background: "#000",
                        }}
                      />
                    ) : (
                      <div
                        style={{
                          aspectRatio: mode === "shorts" ? "9/16" : "16/9",
                          display: "flex",
                          flexDirection: "column",
                          alignItems: "center",
                          justifyContent: "center",
                          background: "rgba(5,5,16,0.5)",
                          gap: "0.75rem",
                        }}
                      >
                        {s.stage === "failed" ? (
                          <span
                            style={{
                              color: "#f87171",
                              fontSize: "0.85rem",
                              padding: "0 1rem",
                              textAlign: "center",
                            }}
                          >
                            {s.error || "Failed to generate"}
                          </span>
                        ) : (
                          <>
                            <Spinner size={28} />
                            <span style={{ color: "#a5b4fc", fontSize: "0.8rem" }}>
                              {s.message || STAGE_LABELS[s.stage] || s.stage}
                            </span>
                          </>
                        )}
                      </div>
                    )}

                    <div style={{ padding: "0.75rem 1rem" }}>
                      <h3 style={{ fontSize: "0.95rem", margin: 0, marginBottom: "0.25rem", fontWeight: 600 }}>
                        {s.subtopic_title}
                      </h3>
                      {s.video_url && (
                        <a
                          href={s.video_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          style={{ color: "#818cf8", fontSize: "0.8rem", textDecoration: "none" }}
                        >
                          Open in new tab
                        </a>
                      )}
                    </div>
                  </div>
                  );
                })}
            </div>
          )}

          {/* Compile + YouTube publish panel. Shorts only need 1 completed
              video (no compile step); other modes need at least 2. */}
          {sessionId &&
            !isRendering &&
            (mode === "shorts"
              ? succeededVideos.length >= 1
              : succeededVideos.length >= 2) && (
              <HomeYouTubePanel
                sessionId={sessionId}
                selectedIndices={Array.from(selected).sort((a, b) => a - b)}
                totalCount={succeededVideos.length}
                canCompile={!loading}
                videoType={mode === "shorts" ? "shorts" : undefined}
              />
            )}

          {/* Fun facts while rendering */}
          {isRendering && subtopics.length > 0 && (
            <div style={{ marginTop: "1.5rem" }}>
              <FactCard />
            </div>
          )}

        </main>
      </div>

      <style>{`
        @keyframes dotBounce {
          0%, 80%, 100% { opacity: 0.3; transform: scale(0.6); }
          40% { opacity: 1; transform: scale(1); }
        }
        @keyframes pulse {
          0%, 100% { opacity: 1; transform: scale(1); }
          50% { opacity: 0.4; transform: scale(1.5); }
        }
        @keyframes sm-drift-a {
          0%, 100% { transform: translate(-50%, 0) scale(1); opacity: 0.9; }
          50%      { transform: translate(-50%, 18px) scale(1.05); opacity: 1; }
        }
        @keyframes sm-drift-b {
          0%, 100% { transform: translate(0, 0) scale(1); }
          50%      { transform: translate(-30px, 20px) scale(1.06); }
        }
        @keyframes sm-drift-c {
          0%, 100% { transform: translate(0, 0) scale(1); }
          50%      { transform: translate(20px, -16px) scale(1.04); }
        }
        @keyframes sm-grad-flow {
          0%   { background-position: 0% 50%; }
          100% { background-position: 200% 50%; }
        }
        @keyframes sm-halo-breathe {
          0%, 100% { opacity: 0.65; transform: scale(1); }
          50%      { opacity: 1;    transform: scale(1.03); }
        }
        .sm-input-glow {
          background: linear-gradient(120deg, #4f46e5, #818cf8, #a855f7, #38bdf8, #4f46e5);
          background-size: 300% 300%;
          animation: sm-grad-flow 8s linear infinite;
        }
        .sm-input-halo {
          animation: sm-halo-breathe 5s ease-in-out infinite;
        }
        .sm-paths-glow {
          display: inline-flex;
          align-items: center;
          padding: 1.5px;
          border-radius: 9px;
          background: linear-gradient(120deg, #4f46e5, #818cf8, #a855f7, #38bdf8, #4f46e5);
          background-size: 300% 300%;
          animation: sm-grad-flow 5s linear infinite;
          text-decoration: none;
          box-shadow: 0 6px 18px rgba(124,58,237,0.28);
          transition: transform 0.15s ease, box-shadow 0.15s ease;
        }
        .sm-paths-glow:hover {
          transform: translateY(-1px);
          box-shadow: 0 8px 22px rgba(124,58,237,0.42);
        }
        .sm-paths-glow-inner {
          display: inline-flex;
          align-items: center;
          gap: 0.4rem;
          padding: 0.4rem 0.85rem;
          border-radius: 7.5px;
          background: rgba(5,5,16,0.92);
          color: #fff;
          font-size: 0.8rem;
          font-weight: 600;
          letter-spacing: 0.01em;
          white-space: nowrap;
        }
        .sm-paths-glow-inner svg { color: #c4b5fd; }
        .sm-chip:hover {
          border-color: rgba(167,139,250,0.55) !important;
          background: rgba(124,58,237,0.18) !important;
          transform: translateY(-1px);
        }
        input:focus {
          outline: none;
        }
        button:hover:not(:disabled) { filter: brightness(1.08); transform: translateY(-1px); }
        aside button:hover {
          background: rgba(79,70,229,0.12) !important;
          border-color: rgba(79,70,229,0.2) !important;
        }
        @media (max-width: 720px) {
          .sm-hero-h1 { font-size: 2.4rem !important; }
          .sm-hero-sub { font-size: 0.95rem !important; }
          .sm-input-row { padding: 0.4rem !important; gap: 0.35rem !important; }
          .sm-input-row input { padding: 0.75rem 0.4rem !important; font-size: 0.95rem !important; }
          .sm-input-row button {
            padding: 0.7rem 0.95rem !important;
            font-size: 0.78rem !important;
            letter-spacing: 0.03em !important;
            border-radius: 10px !important;
          }
          .sm-input-row button .sm-btn-label { display: none; }
          .sm-loading-experience { padding: 1rem 0 !important; }
          .sm-pipeline-row { gap: 0.3rem !important; margin-bottom: 1.25rem !important; flex-wrap: nowrap; }
          .sm-pipeline-pill { padding: 0.4rem 0.55rem !important; gap: 0.35rem !important; }
          .sm-pipeline-label { display: none !important; }
          .sm-pipeline-connector { width: 14px !important; }
          .sm-app-nav { padding: 0.65rem 0.85rem !important; gap: 0.4rem; }
          .sm-app-nav > div:last-child { gap: 0.35rem !important; flex-wrap: nowrap; }
          .sm-app-nav-brand { display: none !important; }
          .sm-app-nav-username { display: none !important; }
          .sm-app-nav-secondary { display: none !important; }
          .sm-app-nav-userpill {
            padding: 0 !important;
            background: transparent !important;
          }
          .sm-app-nav-userpill img,
          .sm-app-nav-userpill > div {
            width: 30px !important;
            height: 30px !important;
          }
          .sm-app-nav a:not(.sm-paths-glow),
          .sm-app-nav button {
            padding: 0.4rem 0.65rem !important;
            font-size: 0.75rem !important;
          }
          .sm-paths-glow-inner {
            padding: 0.35rem 0.7rem !important;
            font-size: 0.75rem !important;
          }
          .sm-app-main { padding: 1.75rem 1rem !important; }
          .sm-subtopic-grid { grid-template-columns: 1fr !important; }
          .sm-history-aside {
            position: fixed !important;
            top: 0 !important;
            right: 0 !important;
            bottom: 0 !important;
            width: 88vw !important;
            max-width: 360px !important;
            min-height: 100vh !important;
            z-index: 200 !important;
            border-right: none !important;
            border-left: 1px solid rgba(255,255,255,0.08) !important;
            box-shadow: -10px 0 40px rgba(0,0,0,0.55) !important;
          }
          .sm-history-backdrop { display: block !important; }
        }
        @media (max-width: 420px) {
          .sm-hero-h1 { font-size: 2rem !important; }
          .sm-app-main { padding: 1.5rem 0.85rem !important; }
        }
      `}</style>
    </div>
  );
}
