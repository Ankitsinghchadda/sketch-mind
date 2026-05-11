"use client";

import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../auth-context";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

type Source = "educational_quota" | "path_quota" | "manual";

interface WaitlistEntry {
  id: string;
  email: string;
  source: Source;
  note: string | null;
  status: "pending" | "contacted" | "granted" | "declined";
  created_at: string;
}

interface Props {
  source: Source;
  /** Inline-status string — e.g. "5/5 free educational videos used". */
  quotaLabel: string;
}

export default function WaitlistCTA({ source, quotaLabel }: Props) {
  const { token } = useAuth();
  const [entry, setEntry] = useState<WaitlistEntry | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchEntry = useCallback(async () => {
    if (!token) {
      setLoading(false);
      return;
    }
    try {
      const res = await fetch(`${API_URL}/api/waitlist/me`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (res.ok) {
        const data = await res.json();
        setEntry(data || null);
      }
    } catch {
      /* ignore — will surface on submit */
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    fetchEntry();
  }, [fetchEntry]);

  async function handleJoin() {
    if (!token || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/api/waitlist`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ source, note: null }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || "Could not join the waitlist");
      }
      setEntry(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not join the waitlist");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) return null;

  // Already on the list — quiet confirmation card.
  if (entry) {
    const granted = entry.status === "granted";
    return (
      <>
        <Frame>
          <div style={{ textAlign: "center", marginBottom: "0.5rem" }}>
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.4rem",
                padding: "0.3rem 0.75rem",
                borderRadius: 999,
                background: granted ? "rgba(34,197,94,0.12)" : "rgba(124,58,237,0.16)",
                border: `1px solid ${granted ? "rgba(34,197,94,0.35)" : "rgba(167,139,250,0.35)"}`,
                fontSize: "0.7rem",
                fontWeight: 700,
                letterSpacing: "0.14em",
                textTransform: "uppercase",
                color: granted ? "#86efac" : "#c4b5fd",
              }}
            >
              <span
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: "50%",
                  background: granted ? "#22c55e" : "#a78bfa",
                  boxShadow: granted ? "0 0 8px #22c55e" : "0 0 8px #a78bfa",
                }}
              />
              {granted ? "Access granted" : "On the waitlist"}
            </span>
          </div>
          <h3
            style={{
              margin: "0.4rem auto 0.6rem",
              maxWidth: 480,
              textAlign: "center",
              fontSize: "1.45rem",
              fontWeight: 800,
              letterSpacing: "-0.02em",
              lineHeight: 1.25,
              color: granted ? "#86efac" : "#ffffff",
            }}
          >
            {granted
              ? "You're in — reload to start using it."
              : "Saved. We'll reach out the moment access opens."}
          </h3>
          <p
            style={{
              color: "#9ca3af",
              fontSize: "0.88rem",
              lineHeight: 1.55,
              textAlign: "center",
              maxWidth: 460,
              margin: "0 auto 1rem",
            }}
          >
            Spots open in signup order. Hang tight — you don't need to do anything else.
          </p>
        </Frame>
        <LocalStyle />
      </>
    );
  }

  // Not on list — join form. The premium upsell.
  return (
    <>
      <Frame>
        <div style={{ textAlign: "center", marginBottom: "0.85rem" }}>
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "0.45rem",
              padding: "0.32rem 0.85rem",
              borderRadius: 999,
              background: "rgba(124,58,237,0.16)",
              border: "1px solid rgba(167,139,250,0.4)",
              fontSize: "0.7rem",
              fontWeight: 700,
              letterSpacing: "0.16em",
              textTransform: "uppercase",
              color: "#ddd6fe",
            }}
          >
            <SparkIcon />
            Pro · Coming Soon
          </span>
        </div>
        <h3
          style={{
            margin: "0 auto 0.6rem",
            maxWidth: 520,
            textAlign: "center",
            fontSize: "1.7rem",
            fontWeight: 800,
            letterSpacing: "-0.025em",
            lineHeight: 1.15,
            background:
              "linear-gradient(135deg, #ffffff 0%, #c4b5fd 45%, #a855f7 100%)",
            WebkitBackgroundClip: "text",
            WebkitTextFillColor: "transparent",
            backgroundClip: "text",
          }}
        >
          Be first in line for unlimited access.
        </h3>
        <p
          style={{
            color: "#9ca3af",
            fontSize: "0.92rem",
            lineHeight: 1.6,
            textAlign: "center",
            maxWidth: 480,
            margin: "0 auto 1.25rem",
          }}
        >
          A paid plan is on the way — bigger limits, faster renders, longer
          explainers. Save your spot and we'll email you the moment it opens.
        </p>

        {/* Three perks */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: "0.6rem",
            marginBottom: "1.25rem",
          }}
        >
          <Perk
            icon={<BoltIcon />}
            title="Higher limits"
            body="Or full unlimited generations"
          />
          <Perk
            icon={<RocketIcon />}
            title="Priority queue"
            body="Faster renders, less waiting"
          />
          <Perk
            icon={<FilmIcon />}
            title="Longer videos"
            body="Higher-res, deeper explainers"
          />
        </div>

        {/* Quota line — small understated reminder */}
        <div
          style={{
            display: "flex",
            justifyContent: "center",
            alignItems: "center",
            gap: "0.4rem",
            marginBottom: "1rem",
            fontSize: "0.7rem",
            color: "#6b7280",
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
              background: "#fca5a5",
              opacity: 0.8,
            }}
          />
          {quotaLabel}
        </div>

        {error && (
          <p
            style={{
              color: "#fca5a5",
              fontSize: "0.85rem",
              margin: "0 0 0.85rem",
              background: "rgba(127,29,29,0.18)",
              border: "1px solid rgba(252,165,165,0.25)",
              borderRadius: 10,
              padding: "0.6rem 0.85rem",
            }}
          >
            {error}
          </p>
        )}

        <button
          onClick={handleJoin}
          disabled={submitting}
          className="wlcta-button"
          style={{
            opacity: submitting ? 0.6 : 1,
            cursor: submitting ? "not-allowed" : "pointer",
          }}
        >
          {submitting ? (
            "Saving your spot…"
          ) : (
            <>
              <span>Save my spot</span>
              <span aria-hidden style={{ fontSize: "1.05rem", lineHeight: 1 }}>→</span>
            </>
          )}
        </button>
      </Frame>
      <LocalStyle />
    </>
  );
}

// ---------------------------------------------------------------------------
// Internal presentational helpers
// ---------------------------------------------------------------------------

// Animated-gradient-border frame with a soft breathing halo behind it.
// Self-contained so the component looks the same wherever it's dropped.
function Frame({ children }: { children: React.ReactNode }) {
  return (
    <div
      style={{
        position: "relative",
        margin: "1.25rem auto",
        maxWidth: 640,
      }}
    >
      <div className="wlcta-halo" aria-hidden />
      <div className="wlcta-glow">
        <div className="wlcta-inner">{children}</div>
      </div>
    </div>
  );
}

function Perk({
  icon,
  title,
  body,
}: {
  icon: React.ReactNode;
  title: string;
  body: string;
}) {
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "0.35rem",
        padding: "0.85rem 0.9rem",
        borderRadius: 12,
        background: "rgba(124,58,237,0.07)",
        border: "1px solid rgba(167,139,250,0.18)",
      }}
    >
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: 28,
          height: 28,
          borderRadius: 8,
          background:
            "linear-gradient(135deg, rgba(79,70,229,0.4), rgba(168,85,247,0.4))",
          border: "1px solid rgba(167,139,250,0.35)",
          color: "#ddd6fe",
        }}
      >
        {icon}
      </div>
      <div
        style={{
          fontSize: "0.84rem",
          fontWeight: 700,
          color: "#fff",
          letterSpacing: "-0.01em",
        }}
      >
        {title}
      </div>
      <div style={{ fontSize: "0.74rem", color: "#9ca3af", lineHeight: 1.45 }}>
        {body}
      </div>
    </div>
  );
}

function SparkIcon() {
  return (
    <svg width={11} height={11} viewBox="0 0 24 24" fill="currentColor" aria-hidden>
      <path d="M12 2l1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8L12 2z" />
    </svg>
  );
}
function BoltIcon() {
  return (
    <svg width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
    </svg>
  );
}
function RocketIcon() {
  return (
    <svg width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M5 13l-3 9 9-3" />
      <path d="M14 5l5 5" />
      <path d="M21 3l-9 9-3 3-3-3 3-3 9-9c2 0 4 2 3 3z" />
    </svg>
  );
}
function FilmIcon() {
  return (
    <svg width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <line x1="3" y1="9" x2="21" y2="9" />
      <line x1="3" y1="15" x2="21" y2="15" />
      <line x1="9" y1="3" x2="9" y2="21" />
      <line x1="15" y1="3" x2="15" y2="21" />
    </svg>
  );
}

// Inline scoped styles (animated gradient border + halo + form polish).
function LocalStyle() {
  return (
    <style>{`
      @keyframes wlcta-grad-flow {
        0%   { background-position: 0% 50%; }
        100% { background-position: 200% 50%; }
      }
      @keyframes wlcta-halo-breathe {
        0%, 100% { opacity: 0.55; transform: scale(1); }
        50%      { opacity: 0.95; transform: scale(1.04); }
      }
      .wlcta-halo {
        position: absolute;
        inset: -28px;
        border-radius: 32px;
        background:
          radial-gradient(ellipse at 25% 50%, rgba(124,58,237,0.32), transparent 60%),
          radial-gradient(ellipse at 80% 50%, rgba(56,189,248,0.22), transparent 60%);
        filter: blur(34px);
        pointer-events: none;
        z-index: 0;
        animation: wlcta-halo-breathe 5s ease-in-out infinite;
      }
      .wlcta-glow {
        position: relative;
        z-index: 1;
        border-radius: 22px;
        padding: 1.5px;
        background: linear-gradient(120deg, #4f46e5, #818cf8, #a855f7, #38bdf8, #4f46e5);
        background-size: 300% 300%;
        animation: wlcta-grad-flow 8s linear infinite;
        box-shadow: 0 24px 60px rgba(79,70,229,0.28);
      }
      .wlcta-inner {
        border-radius: 20.5px;
        padding: 1.5rem 1.5rem 1.4rem;
        background: linear-gradient(180deg, rgba(15,15,40,0.96) 0%, rgba(8,8,24,0.96) 100%);
      }
      .wlcta-button {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 0.5rem;
        width: 100%;
        padding: 0.95rem 1.4rem;
        border-radius: 14px;
        border: none;
        background: linear-gradient(135deg, #4f46e5, #a855f7);
        color: #fff;
        font-size: 0.9rem;
        font-weight: 700;
        letter-spacing: 0.04em;
        text-transform: uppercase;
        box-shadow: 0 12px 36px rgba(124,58,237,0.5);
        transition: transform 0.15s ease, filter 0.15s ease, box-shadow 0.15s ease;
      }
      .wlcta-button:hover:not(:disabled) {
        transform: translateY(-1px);
        filter: brightness(1.08);
        box-shadow: 0 16px 44px rgba(124,58,237,0.6);
      }
      @media (max-width: 480px) {
        .wlcta-inner { padding: 1.25rem 1.1rem 1.1rem; }
        .wlcta-halo { inset: -18px; }
      }
    `}</style>
  );
}
