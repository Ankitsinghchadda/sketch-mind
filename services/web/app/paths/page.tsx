"use client";
import { useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "../auth-context";
import WaitlistCTA from "../components/WaitlistCTA";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

interface PathTopic {
  topic: string;
  session_id: string | null;
  completed: boolean;
}

interface LearningPath {
  id: string;
  title: string;
  topics: PathTopic[];
  current_index: number;
}

export default function PathsListPage() {
  const router = useRouter();
  const { user, token, loading: authLoading, logout } = useAuth();
  const [paths, setPaths] = useState<LearningPath[]>([]);
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<{
    id: string;
    title: string;
  } | null>(null);
  const [deleting, setDeleting] = useState(false);
  // Per-user lifetime quota for path creations. Admins return unlimited=true.
  const [quota, setQuota] = useState<{
    is_admin: boolean;
    unlimited: boolean;
    path_used: number;
    path_limit: number;
  } | null>(null);

  const fetchPaths = useCallback(async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/api/paths`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setPaths(await res.json());
    } catch {
      /* ignore */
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
    } catch {
      /* ignore */
    }
  }, [token]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.push("/");
      return;
    }
    if (user) {
      fetchPaths();
      fetchQuota();
    }
  }, [user, authLoading, router, fetchPaths, fetchQuota]);

  const pathQuotaExhausted = !!(
    quota &&
    !quota.unlimited &&
    quota.path_used >= quota.path_limit
  );

  async function handleCreate() {
    if (!token) return;
    const trimmedTitle = title.trim();
    if (!trimmedTitle) {
      setError("Add a path title.");
      return;
    }
    if (pathQuotaExhausted) {
      setError(
        `You've used all ${quota?.path_limit} of your free learning paths.`,
      );
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/api/paths`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ title: trimmedTitle, topics: [] }),
      });
      // 429 = lifetime path quota hit. Server's message is the source of truth.
      if (res.status === 429) {
        const data = await res.json().catch(() => ({}));
        setError(data.detail || "You've used your free learning paths.");
        setSubmitting(false);
        fetchQuota();
        return;
      }
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || "Failed to create path");
      }
      const created = await res.json();
      // Refresh quota before navigating so the indicator on return is fresh.
      fetchQuota();
      router.push(`/paths/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create path");
      setSubmitting(false);
    }
  }

  async function confirmDelete() {
    if (!token || !pendingDelete) return;
    const id = pendingDelete.id;
    setDeleting(true);
    try {
      const res = await fetch(`${API_URL}/api/paths/${id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) setPaths((prev) => prev.filter((p) => p.id !== id));
    } catch {
      /* ignore */
    } finally {
      setDeleting(false);
      setPendingDelete(null);
    }
  }

  if (authLoading || !user) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "#050510",
          color: "#888",
        }}
      >
        Loading...
      </div>
    );
  }

  return (
    <div
      style={{
        minHeight: "100vh",
        background: "#050510",
        color: "#ededed",
        position: "relative",
        overflow: "hidden",
      }}
    >
      {/* Delete confirmation modal — replaces the browser-native confirm(). */}
      {pendingDelete && (
        <div
          onClick={() => !deleting && setPendingDelete(null)}
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 200,
            background: "rgba(5,5,16,0.7)",
            backdropFilter: "blur(8px)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "1rem",
            cursor: deleting ? "not-allowed" : "pointer",
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              cursor: "default",
              width: "100%",
              maxWidth: 440,
              background: "linear-gradient(180deg, rgba(15,15,35,0.96) 0%, rgba(10,10,30,0.96) 100%)",
              border: "1px solid rgba(239,68,68,0.3)",
              borderRadius: 16,
              padding: "1.5rem",
              boxShadow: "0 20px 60px rgba(0,0,0,0.5), 0 0 30px rgba(239,68,68,0.12)",
            }}
          >
            <div
              style={{
                fontSize: "0.7rem",
                fontWeight: 700,
                color: "#f87171",
                textTransform: "uppercase",
                letterSpacing: "0.08em",
                marginBottom: "0.4rem",
              }}
            >
              Delete learning path
            </div>
            <h3
              style={{
                margin: "0 0 0.4rem",
                fontSize: "1.05rem",
                fontWeight: 700,
                color: "#ededed",
              }}
            >
              {pendingDelete.title}
            </h3>
            <p
              style={{
                margin: "0 0 1.25rem",
                fontSize: "0.88rem",
                color: "#aaa",
                lineHeight: 1.5,
              }}
            >
              This permanently removes the path and your progress on it.
            </p>
            <div
              style={{
                display: "flex",
                gap: "0.6rem",
                justifyContent: "flex-end",
              }}
            >
              <button
                onClick={() => setPendingDelete(null)}
                disabled={deleting}
                style={{
                  padding: "0.55rem 1.1rem",
                  borderRadius: 10,
                  border: "1px solid rgba(255,255,255,0.1)",
                  background: "transparent",
                  color: "#aaa",
                  fontSize: "0.85rem",
                  fontWeight: 500,
                  cursor: deleting ? "not-allowed" : "pointer",
                }}
              >
                Cancel
              </button>
              <button
                onClick={confirmDelete}
                disabled={deleting}
                style={{
                  padding: "0.55rem 1.25rem",
                  borderRadius: 10,
                  border: "none",
                  background: deleting
                    ? "rgba(239,68,68,0.4)"
                    : "linear-gradient(135deg, #dc2626, #ef4444)",
                  color: "#fff",
                  fontSize: "0.85rem",
                  fontWeight: 600,
                  cursor: deleting ? "not-allowed" : "pointer",
                  boxShadow: deleting
                    ? "none"
                    : "0 4px 14px rgba(239,68,68,0.35)",
                }}
              >
                {deleting ? "Deleting..." : "Delete path"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Dot grid overlay */}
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
      {/* Background orbs */}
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
            "radial-gradient(ellipse, rgba(124,58,237,0.20) 0%, rgba(79,70,229,0.08) 35%, transparent 70%)",
          filter: "blur(70px)",
          pointerEvents: "none",
          animation: "paths-drift-a 20s ease-in-out infinite",
          zIndex: 0,
        }}
      />
      <div
        aria-hidden
        style={{
          position: "fixed",
          top: "30%",
          right: "-10%",
          width: 500,
          height: 500,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(168,85,247,0.12) 0%, transparent 70%)",
          filter: "blur(80px)",
          pointerEvents: "none",
          animation: "paths-drift-b 24s ease-in-out infinite",
          zIndex: 0,
        }}
      />

      {/* Nav bar */}
      <nav
        className="paths-nav"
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
        <a
          href="/app"
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.5rem",
            textDecoration: "none",
            color: "inherit",
          }}
        >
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
          <span
            style={{
              fontSize: "1.15rem",
              fontWeight: 700,
              letterSpacing: "-0.02em",
            }}
          >
            SketchMind
          </span>
        </a>

        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          <a
            href="/app"
            style={{
              padding: "0.45rem 0.9rem",
              borderRadius: 8,
              border: "1px solid rgba(255,255,255,0.1)",
              color: "#ccc",
              fontSize: "0.8rem",
              textDecoration: "none",
              transition: "all 0.2s",
            }}
          >
            Home
          </a>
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
        </div>
      </nav>

      <main
        className="paths-main"
        style={{
          maxWidth: 900,
          margin: "0 auto",
          padding: "3rem 1.5rem",
          position: "relative",
          zIndex: 1,
        }}
      >
        {/* Hero — matches /app's composition: small uppercase eyebrow, single
            gradient headline, soft radial glow behind. */}
        <div style={{ textAlign: "center", marginBottom: "2.5rem", position: "relative" }}>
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
              Learning Paths
            </div>
            <h1
              className="paths-hero-h1"
              style={{
                fontSize: "3.4rem",
                fontWeight: 800,
                margin: "0 auto 1rem",
                maxWidth: 820,
                letterSpacing: "-0.045em",
                lineHeight: 1.02,
                background:
                  "linear-gradient(135deg, #ffffff 0%, #c4b5fd 40%, #a855f7 100%)",
                WebkitBackgroundClip: "text",
                WebkitTextFillColor: "transparent",
                backgroundClip: "text",
              }}
            >
              Build a syllabus, finish it.
            </h1>
            <p
              style={{
                color: "#9ca3af",
                fontSize: "1.05rem",
                lineHeight: 1.6,
                maxWidth: 540,
                margin: "0 auto",
              }}
            >
              Drop a topic. An ordered curriculum, with a quick quiz between
              every video.
            </p>
          </div>
          {/* Waitlist CTA for users who exhausted the lifetime path quota.
              Replaces the dead-end "Lifetime path quota reached" button. */}
          {pathQuotaExhausted && quota && (
            <div style={{ marginTop: "1.5rem", position: "relative", zIndex: 1 }}>
              <WaitlistCTA
                source="path_quota"
                quotaLabel={`${quota.path_used}/${quota.path_limit} free learning paths used`}
              />
            </div>
          )}
        </div>

        {/* Create form — gradient-bordered, glassy input matching /app's
            search field. Collapsed state is a single search-style row;
            expanded shows path-title input + AI build button. */}
        <div
          style={{
            position: "relative",
            maxWidth: 720,
            margin: "0 auto 2rem",
          }}
        >
          {/* Soft breathing halo */}
          <div
            aria-hidden
            className="paths-input-halo"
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
            className="paths-input-glow"
            style={{
              position: "relative",
              zIndex: 1,
              borderRadius: 20,
              padding: 1.5,
            }}
          >
            <div
              style={{
                position: "relative",
                zIndex: 1,
                borderRadius: 18.5,
                background: "rgba(8,8,22,0.96)",
                backdropFilter: "blur(18px) saturate(140%)",
                WebkitBackdropFilter: "blur(18px) saturate(140%)",
                boxShadow: "inset 0 1px 0 rgba(255,255,255,0.05)",
                overflow: "hidden",
              }}
            >
              {!creating ? (
                <button
                  onClick={() => !pathQuotaExhausted && setCreating(true)}
                  disabled={pathQuotaExhausted}
                  className="paths-create-row"
                  style={{
                    width: "100%",
                    display: "flex",
                    alignItems: "center",
                    gap: "0.5rem",
                    padding: "0.5rem",
                    background: "transparent",
                    border: "none",
                    color: pathQuotaExhausted ? "#666" : "#cbd5e1",
                    cursor: pathQuotaExhausted ? "not-allowed" : "pointer",
                    textAlign: "left",
                  }}
                >
                  <span
                    aria-hidden
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      justifyContent: "center",
                      width: 36,
                      height: 36,
                      borderRadius: 10,
                      background: "rgba(124,58,237,0.16)",
                      color: "#c4b5fd",
                      flexShrink: 0,
                    }}
                  >
                    <svg
                      width={18}
                      height={18}
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={2.2}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <line x1="12" y1="5" x2="12" y2="19" />
                      <line x1="5" y1="12" x2="19" y2="12" />
                    </svg>
                  </span>
                  <span
                    style={{
                      flex: 1,
                      padding: "0.65rem 0.25rem",
                      fontSize: "0.95rem",
                      fontWeight: 500,
                    }}
                  >
                    {pathQuotaExhausted
                      ? "Lifetime path quota reached"
                      : "Create a new learning path…"}
                  </span>
                  {!pathQuotaExhausted && (
                    <span
                      style={{
                        padding: "0.55rem 1.1rem",
                        borderRadius: 12,
                        background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
                        color: "#fff",
                        fontSize: "0.78rem",
                        fontWeight: 700,
                        letterSpacing: "0.04em",
                        textTransform: "uppercase",
                        boxShadow: "0 4px 14px rgba(79,70,229,0.4)",
                        whiteSpace: "nowrap",
                      }}
                    >
                      Start
                    </span>
                  )}
                </button>
              ) : (
                <div style={{ padding: "0.5rem", display: "flex", flexDirection: "column", gap: "0.6rem" }}>
                  <div className="paths-create-input-row" style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                    <span
                      aria-hidden
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        justifyContent: "center",
                        paddingLeft: "0.75rem",
                        color: "#a78bfa",
                        flexShrink: 0,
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
                        <circle cx="6" cy="6" r="2" />
                        <circle cx="6" cy="18" r="2" />
                        <circle cx="18" cy="12" r="2" />
                        <path d="M8 6h6a4 4 0 014 4v0a4 4 0 01-4 4H8" />
                      </svg>
                    </span>
                    <input
                      type="text"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !submitting) handleCreate();
                        if (e.key === "Escape") {
                          setCreating(false);
                          setTitle("");
                          setError(null);
                        }
                      }}
                      placeholder="e.g. Calculus Fundamentals, Data Structures"
                      autoFocus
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
                      onClick={handleCreate}
                      disabled={submitting || pathQuotaExhausted || !title.trim()}
                      style={{
                        padding: "0.85rem 1.4rem",
                        borderRadius: 12,
                        border: "none",
                        background:
                          submitting || pathQuotaExhausted || !title.trim()
                            ? "rgba(79,70,229,0.3)"
                            : "linear-gradient(135deg, #4f46e5, #a855f7)",
                        color: "#fff",
                        fontSize: "0.85rem",
                        fontWeight: 700,
                        letterSpacing: "0.04em",
                        textTransform: "uppercase",
                        cursor:
                          submitting || pathQuotaExhausted || !title.trim()
                            ? "not-allowed"
                            : "pointer",
                        boxShadow:
                          submitting || pathQuotaExhausted || !title.trim()
                            ? "none"
                            : "0 8px 24px rgba(124,58,237,0.45)",
                        whiteSpace: "nowrap",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: "0.5rem",
                      }}
                    >
                      {submitting ? "Designing…" : pathQuotaExhausted ? "Quota reached" : (
                        <>
                          <span className="paths-btn-label">Build</span>
                          <span aria-hidden style={{ fontSize: "1rem", lineHeight: 1 }}>→</span>
                        </>
                      )}
                    </button>
                  </div>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "0 0.5rem 0.25rem",
                      gap: "0.5rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <span style={{ fontSize: "0.74rem", color: "#6b7280" }}>
                      AI designs the syllabus. You can edit topics after.
                    </span>
                    <button
                      onClick={() => {
                        setCreating(false);
                        setTitle("");
                        setError(null);
                      }}
                      style={{
                        padding: "0.3rem 0.7rem",
                        borderRadius: 8,
                        border: "1px solid rgba(255,255,255,0.08)",
                        background: "transparent",
                        color: "#9ca3af",
                        fontSize: "0.74rem",
                        cursor: "pointer",
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>

        {error && (
          <p
            style={{
              color: "#f87171",
              fontSize: "0.85rem",
              textAlign: "center",
              marginBottom: "1rem",
            }}
          >
            {error}
          </p>
        )}

        {/* Lifetime quota — understated below the create row */}
        {quota && !quota.unlimited && (
          <div
            style={{
              display: "flex",
              justifyContent: "center",
              alignItems: "center",
              gap: "0.5rem",
              marginBottom: "2rem",
              fontSize: "0.72rem",
              color: pathQuotaExhausted ? "#fca5a5" : "#6b7280",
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
                background: pathQuotaExhausted ? "#fca5a5" : "#a78bfa",
                opacity: 0.8,
              }}
            />
            {pathQuotaExhausted
              ? `Lifetime cap reached · ${quota.path_used}/${quota.path_limit}`
              : `${quota.path_used} of ${quota.path_limit} free paths used`}
          </div>
        )}

        {/* Paths list */}
        {paths.length === 0 ? (
          <div
            style={{
              textAlign: "center",
              padding: "3rem 2rem",
              borderRadius: 16,
              border: "1px dashed rgba(255,255,255,0.08)",
              color: "#666",
              maxWidth: 720,
              margin: "0 auto",
            }}
          >
            <p style={{ margin: 0, fontSize: "0.95rem" }}>
              No learning paths yet. Create one above to get started.
            </p>
          </div>
        ) : (
          <>
            <div
              style={{
                display: "flex",
                alignItems: "baseline",
                justifyContent: "space-between",
                margin: "0 auto 0.85rem",
                maxWidth: 720,
                padding: "0 0.25rem",
              }}
            >
              <span
                style={{
                  fontSize: "0.72rem",
                  fontWeight: 700,
                  letterSpacing: "0.16em",
                  textTransform: "uppercase",
                  color: "#a78bfa",
                }}
              >
                Your paths
              </span>
              <span style={{ fontSize: "0.72rem", color: "#6b7280", fontWeight: 500 }}>
                {paths.length} total
              </span>
            </div>
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                gap: "0.85rem",
                maxWidth: 720,
                margin: "0 auto",
              }}
            >
              {paths.map((p) => {
                const total = p.topics.length;
                const done = p.topics.filter((t) => t.completed).length;
                const pct = total === 0 ? 0 : Math.round((done / total) * 100);
                const isComplete = total > 0 && done === total;
                return (
                  <div
                    key={p.id}
                    className="paths-card"
                    style={{
                      position: "relative",
                      background: "rgba(15,15,35,0.6)",
                      backdropFilter: "blur(8px)",
                      border: "1px solid rgba(255,255,255,0.06)",
                      borderRadius: 16,
                      padding: "1.1rem 1.25rem",
                      transition: "transform 0.18s ease, border-color 0.18s ease, background 0.18s ease, box-shadow 0.18s ease",
                      cursor: "pointer",
                    }}
                    onClick={() => router.push(`/paths/${p.id}`)}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "flex-start",
                        gap: "0.85rem",
                        marginBottom: "0.85rem",
                      }}
                    >
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <h3
                          style={{
                            margin: "0 0 0.35rem",
                            fontSize: "1.08rem",
                            fontWeight: 700,
                            color: "#fff",
                            letterSpacing: "-0.01em",
                            lineHeight: 1.25,
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                          }}
                        >
                          {p.title}
                        </h3>
                        <div
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: "0.5rem",
                            fontSize: "0.74rem",
                            color: "#9ca3af",
                          }}
                        >
                          <span>
                            {total} topic{total !== 1 ? "s" : ""}
                          </span>
                          <span style={{ opacity: 0.4 }}>·</span>
                          <span style={{ color: isComplete ? "#86efac" : "#9ca3af" }}>
                            {done}/{total} completed
                          </span>
                          {isComplete && (
                            <span
                              style={{
                                marginLeft: "0.35rem",
                                padding: "0.1rem 0.45rem",
                                borderRadius: 999,
                                background: "rgba(34,197,94,0.12)",
                                border: "1px solid rgba(34,197,94,0.28)",
                                color: "#86efac",
                                fontSize: "0.65rem",
                                fontWeight: 700,
                                letterSpacing: "0.06em",
                                textTransform: "uppercase",
                              }}
                            >
                              Done
                            </span>
                          )}
                        </div>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexShrink: 0 }}>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            setPendingDelete({ id: p.id, title: p.title });
                          }}
                          aria-label="Delete path"
                          className="paths-card-delete"
                          style={{
                            width: 30,
                            height: 30,
                            borderRadius: 8,
                            border: "1px solid rgba(239,68,68,0.18)",
                            background: "transparent",
                            color: "#f87171",
                            cursor: "pointer",
                            display: "inline-flex",
                            alignItems: "center",
                            justifyContent: "center",
                            transition: "all 0.15s ease",
                          }}
                        >
                          <svg
                            width={14}
                            height={14}
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth={2.2}
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <polyline points="3 6 5 6 21 6" />
                            <path d="M19 6l-1 14a2 2 0 01-2 2H8a2 2 0 01-2-2L5 6" />
                            <path d="M10 11v6" />
                            <path d="M14 11v6" />
                          </svg>
                        </button>
                        <span
                          aria-hidden
                          className="paths-card-arrow"
                          style={{
                            color: "#a78bfa",
                            fontSize: "1rem",
                            opacity: 0.7,
                            transition: "transform 0.18s ease, opacity 0.18s ease",
                          }}
                        >
                          →
                        </span>
                      </div>
                    </div>
                    {/* Progress bar */}
                    <div
                      style={{
                        height: 6,
                        borderRadius: 3,
                        background: "rgba(255,255,255,0.05)",
                        overflow: "hidden",
                      }}
                    >
                      <div
                        style={{
                          height: "100%",
                          width: `${pct}%`,
                          background: isComplete
                            ? "linear-gradient(90deg, #22c55e, #4ade80)"
                            : "linear-gradient(90deg, #4f46e5, #a855f7)",
                          transition: "width 0.4s ease",
                          boxShadow: isComplete
                            ? "0 0 14px rgba(34,197,94,0.45)"
                            : "0 0 14px rgba(124,58,237,0.4)",
                        }}
                      />
                    </div>
                    <div
                      style={{
                        marginTop: "0.5rem",
                        fontSize: "0.7rem",
                        color: isComplete ? "#86efac" : "#a5b4fc",
                        fontWeight: 600,
                        letterSpacing: "0.02em",
                      }}
                    >
                      {pct}% complete
                    </div>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </main>

      <style>{`
        input:focus { outline: none; }
        button:hover:not(:disabled) { filter: brightness(1.08); }
        @keyframes paths-drift-a {
          0%, 100% { transform: translate(-50%, 0) scale(1); }
          50%      { transform: translate(-50%, 18px) scale(1.05); }
        }
        @keyframes paths-drift-b {
          0%, 100% { transform: translate(0, 0) scale(1); }
          50%      { transform: translate(-30px, 20px) scale(1.06); }
        }
        @keyframes paths-grad-flow {
          0%   { background-position: 0% 50%; }
          100% { background-position: 200% 50%; }
        }
        @keyframes paths-halo-breathe {
          0%, 100% { opacity: 0.65; transform: scale(1); }
          50%      { opacity: 1;    transform: scale(1.03); }
        }
        .paths-input-glow {
          background: linear-gradient(120deg, #4f46e5, #818cf8, #a855f7, #38bdf8, #4f46e5);
          background-size: 300% 300%;
          animation: paths-grad-flow 8s linear infinite;
        }
        .paths-input-halo {
          animation: paths-halo-breathe 5s ease-in-out infinite;
        }
        .paths-card {
          position: relative;
        }
        .paths-card:hover {
          transform: translateY(-2px);
          border-color: rgba(167,139,250,0.45) !important;
          background: rgba(20,20,42,0.7) !important;
          box-shadow: 0 12px 40px rgba(79,70,229,0.18);
        }
        .paths-card:hover .paths-card-arrow {
          transform: translateX(3px);
          opacity: 1;
        }
        .paths-card-delete:hover {
          background: rgba(239,68,68,0.12) !important;
          border-color: rgba(239,68,68,0.4) !important;
          color: #fca5a5 !important;
        }
        .paths-create-row:hover:not(:disabled) {
          background: rgba(124,58,237,0.06) !important;
        }
        @media (max-width: 720px) {
          .paths-hero-h1 { font-size: 2.4rem !important; }
          .paths-nav { padding: 0.75rem 1rem !important; }
          .paths-main { padding: 2rem 1rem !important; }
          .paths-create-input-row { gap: 0.35rem !important; }
          .paths-create-input-row > span:first-child { display: none !important; }
          .paths-create-input-row input { padding: 0.75rem 0.4rem !important; font-size: 0.95rem !important; }
          .paths-create-input-row button {
            padding: 0.7rem 0.95rem !important;
            font-size: 0.78rem !important;
            letter-spacing: 0.03em !important;
            border-radius: 10px !important;
          }
          .paths-create-input-row button .paths-btn-label { display: none; }
        }
        @media (max-width: 420px) {
          .paths-hero-h1 { font-size: 2rem !important; }
          .paths-main { padding: 1.5rem 0.85rem !important; }
        }
      `}</style>
    </div>
  );
}
