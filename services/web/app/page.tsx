"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "./auth-context";

// ---------------------------------------------------------------------------
// Static content
// ---------------------------------------------------------------------------

const STEPS = [
  {
    n: "01",
    title: "Drop a topic",
    body: "Type any concept — \"the Pythagorean theorem\", \"backpropagation\", \"how DNS resolves a name\". No prep, no scripts.",
  },
  {
    n: "02",
    title: "Agents do the work",
    body: "A research agent splits the topic into chapters. A scriptwriter, a Manim coder, and a render-and-fix loop turn each chapter into animation.",
  },
  {
    n: "03",
    title: "Watch & learn",
    body: "Get narrated 60–90s explainers in minutes. Bundle them into a quiz-gated learning path you can actually finish.",
  },
];

const FEATURES = [
  {
    icon: "play",
    title: "Single videos",
    body: "One topic, one polished animated explainer with narration. Ready in minutes — no prompting, no editing.",
  },
  {
    icon: "path",
    title: "Learning paths",
    body: "A multi-topic syllabus, generated and ordered for you. Each topic unlocks after you pass its quiz.",
  },
  {
    icon: "quiz",
    title: "Adaptive quizzes",
    body: "Five-question MCQs after every video. Answers and explanations stay server-side until you submit.",
  },
  {
    icon: "manim",
    title: "Manim-quality animation",
    body: "The same engine 3Blue1Brown uses. A render-and-fix loop catches errors and retries until it compiles.",
  },
  {
    icon: "cache",
    title: "Smart semantic cache",
    body: "pgvector reuses videos for similar topics across users. Faster results when someone has already asked.",
  },
  {
    icon: "library",
    title: "Save your library",
    body: "Sign in once. Every video and path you create is saved, replayable, and shareable.",
  },
];

const USE_CASES = [
  {
    title: "Math",
    items: ["Linear algebra", "Calculus", "Probability", "Trigonometry", "Statistics"],
  },
  {
    title: "Computer Science",
    items: ["Binary search", "Recursion", "Backpropagation", "Big-O", "Hash maps"],
  },
  {
    title: "Sciences",
    items: ["Photosynthesis", "Krebs cycle", "Newton's laws", "DNA replication"],
  },
  {
    title: "Business & Econ",
    items: ["Supply & demand", "Compound interest", "Game theory", "Inflation"],
  },
];

const TECH = ["Manim", "Gemini 2.5", "Next.js", "FastAPI", "Cloud Run", "pgvector"];

const PRICING = [
  {
    tier: "Free",
    price: "$0",
    cadence: "forever",
    tagline: "Everything you need to try the product end-to-end.",
    features: [
      "5 single videos",
      "2 learning paths",
      "Quiz between every topic",
      "Save & replay your library",
      "Community support",
    ],
    cta: { label: "Sign in to start", href: "/login" },
    highlight: false,
  },
  {
    tier: "Pro",
    price: "Soon",
    cadence: "join the waitlist",
    tagline: "For learners and creators who burn through the free tier in a day.",
    features: [
      "Unlimited single videos",
      "Unlimited learning paths",
      "Priority render queue",
      "Longer-form explainers",
      "Email support",
    ],
    cta: { label: "Join the waitlist", href: "/login" },
    highlight: true,
  },
  {
    tier: "Custom",
    price: "Talk to us",
    cadence: "for teams & schools",
    tagline: "Branding, SSO, and custom workflows for organizations.",
    features: [
      "Everything in Pro",
      "Team workspaces",
      "SSO + admin controls",
      "Custom branding",
      "Dedicated support",
    ],
    cta: { label: "Contact sales", href: "mailto:hello@sketchmind.app" },
    highlight: false,
  },
];

const FAQ = [
  {
    q: "How long does a video take?",
    a: "Most single videos finish in 3–6 minutes. Subtopics in a learning path render in parallel — the next two topics prefetch in the background while you watch the first.",
  },
  {
    q: "Is it really free?",
    a: "Sign in with Google and you get 5 free educational videos and 2 free learning paths — no credit card. When you've used those up, you can join the waitlist for Pro.",
  },
  {
    q: "What kind of topics work best?",
    a: "Anything teachable in a short visual explainer — math, CS, physics, economics, biology. Concrete, well-defined concepts beat vague ones.",
  },
  {
    q: "Can I download the videos?",
    a: "Yes. Every generated video is hosted publicly and downloadable. Stitch them together or share the link directly.",
  },
  {
    q: "What's a learning path?",
    a: "An ordered curriculum on a broader topic — say, \"Linear Algebra\". SketchMind generates 3–6 sub-topics, you pass a quiz to unlock the next, and the next two topics start rendering before you get to them.",
  },
  {
    q: "Is the animation actually good?",
    a: "It's Manim — the same Python library Grant Sanderson built for 3Blue1Brown. We wrap it in a render-and-fix agent loop so failed compiles auto-retry until they work.",
  },
];

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

export default function Landing() {
  const { user, loading: authLoading } = useAuth();
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const ctaHref = user ? "/app" : "/login";
  const ctaLabel = user ? "Open app" : "Sign in to start";

  return (
    <div style={{ minHeight: "100vh", background: "#050510", overflow: "hidden", position: "relative" }}>
      <BackgroundFx />
      <Nav scrolled={scrolled} user={user} authLoading={authLoading} />

      <main style={{ position: "relative", zIndex: 1 }}>
        <Hero ctaHref={ctaHref} ctaLabel={ctaLabel} />
        <SectionFeatureSplit isAuthed={!!user} />
        <TechStrip />
        <TrustStrip />
        <SectionHowItWorks />
        <SectionFeatures />
        <SectionUseCases />
        <SectionPricing />
        <SectionFaq />
        <FinalCta ctaHref={ctaHref} ctaLabel={ctaLabel} />
      </main>

      <Footer />

      <style>{`
        * { box-sizing: border-box; }
        html { scroll-behavior: smooth; }
        @keyframes fadeUp {
          from { opacity: 0; transform: translateY(14px); }
          to { opacity: 1; transform: translateY(0); }
        }
        @keyframes floaty {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-6px); }
        }
        @keyframes pulseDot {
          0%, 100% { opacity: 1; transform: scale(1); }
          50% { opacity: 0.5; transform: scale(1.4); }
        }
        @keyframes shimmer {
          0% { transform: translateX(-100%); }
          100% { transform: translateX(100%); }
        }
        @keyframes blinkCaret {
          0%, 100% { opacity: 1; }
          50%      { opacity: 0; }
        }
        .sm-hero-preview:hover {
          transform: translateY(-2px);
          box-shadow: 0 36px 100px rgba(124,58,237,0.32), 0 12px 36px rgba(0,0,0,0.55) !important;
        }
        @keyframes sm-aurora-spin-a {
          0%   { transform: rotate(0deg) scale(1); }
          50%  { transform: rotate(180deg) scale(1.08); }
          100% { transform: rotate(360deg) scale(1); }
        }
        @keyframes sm-aurora-spin-b {
          0%   { transform: rotate(0deg) scale(1.04); }
          100% { transform: rotate(-360deg) scale(1.04); }
        }
        @keyframes sm-orb-drift {
          0%, 100% { transform: translate(-50%, 0) scale(1); }
          50%      { transform: translate(-50%, 22px) scale(1.05); }
        }
        .sm-aurora-1 { animation: sm-aurora-spin-a 14s linear infinite; transform-origin: 50% 50%; }
        .sm-aurora-2 { animation: sm-aurora-spin-b 22s linear infinite; transform-origin: 50% 50%; }
        a, button { -webkit-tap-highlight-color: transparent; }
        .sm-cta { transition: transform 0.15s ease, filter 0.15s ease, box-shadow 0.15s ease; }
        .sm-cta:hover { filter: brightness(1.1); transform: translateY(-1px); }
        .sm-card { transition: transform 0.2s ease, border-color 0.2s ease, background 0.2s ease, box-shadow 0.2s ease; }
        .sm-card:hover { transform: translateY(-3px); border-color: rgba(167,139,250,0.35) !important; }
        .sm-faq summary { list-style: none; cursor: pointer; }
        .sm-faq summary::-webkit-details-marker { display: none; }
        .sm-faq[open] summary .sm-faq-icon { transform: rotate(45deg); }
        .sm-marquee { display: flex; gap: 3rem; animation: marquee 30s linear infinite; }
        @keyframes marquee {
          from { transform: translateX(0); }
          to { transform: translateX(-50%); }
        }
        @media (max-width: 720px) {
          .sm-hero-h1 { font-size: 2.6rem !important; }
          .sm-hero-sub { font-size: 1rem !important; }
          .sm-section-h { font-size: 2rem !important; }
          .sm-nav-links { display: none !important; }
          .sm-pricing-grid { grid-template-columns: 1fr !important; }
        }
      `}</style>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Background ambience (gradient orbs + grid + mesh)
// ---------------------------------------------------------------------------

function BackgroundFx() {
  return (
    <>
      <div
        aria-hidden
        style={{
          position: "absolute",
          inset: 0,
          backgroundImage:
            "linear-gradient(rgba(255,255,255,0.022) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.022) 1px, transparent 1px)",
          backgroundSize: "60px 60px",
          maskImage:
            "radial-gradient(ellipse 70% 50% at 50% 0%, #000 40%, transparent 100%)",
          WebkitMaskImage:
            "radial-gradient(ellipse 70% 50% at 50% 0%, #000 40%, transparent 100%)",
          pointerEvents: "none",
        }}
      />
      <div
        aria-hidden
        style={{
          position: "absolute",
          top: -240,
          left: "50%",
          width: 1100,
          height: 1100,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(124,58,237,0.22) 0%, rgba(79,70,229,0.10) 35%, transparent 70%)",
          filter: "blur(50px)",
          pointerEvents: "none",
          animation: "sm-orb-drift 18s ease-in-out infinite",
        }}
      />
      <div
        aria-hidden
        style={{
          position: "absolute",
          top: "32%",
          right: "-12%",
          width: 600,
          height: 600,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(168,85,247,0.10) 0%, transparent 70%)",
          filter: "blur(70px)",
          pointerEvents: "none",
        }}
      />
      <div
        aria-hidden
        style={{
          position: "absolute",
          top: "70%",
          left: "-10%",
          width: 540,
          height: 540,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(56,189,248,0.10) 0%, transparent 70%)",
          filter: "blur(70px)",
          pointerEvents: "none",
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------------------
// Nav
// ---------------------------------------------------------------------------

function Nav({
  scrolled,
  user,
  authLoading,
}: {
  scrolled: boolean;
  user: ReturnType<typeof useAuth>["user"];
  authLoading: boolean;
}) {
  return (
    <nav
      style={{
        position: "sticky",
        top: 0,
        zIndex: 50,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        padding: "0.85rem 1.5rem",
        borderBottom: scrolled
          ? "1px solid rgba(255,255,255,0.08)"
          : "1px solid transparent",
        background: scrolled ? "rgba(5,5,16,0.72)" : "transparent",
        backdropFilter: scrolled ? "blur(14px) saturate(140%)" : "none",
        WebkitBackdropFilter: scrolled ? "blur(14px) saturate(140%)" : "none",
        transition: "background 0.25s ease, border-color 0.25s ease",
      }}
    >
      <Link
        href="/"
        style={{
          display: "flex",
          alignItems: "center",
          gap: "0.6rem",
          textDecoration: "none",
          color: "#fff",
        }}
      >
        <Logo />
        <span style={{ fontSize: "1.1rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
          SketchMind
        </span>
      </Link>

      <div className="sm-nav-links" style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
        <NavLink href="#features">Features</NavLink>
        <NavLink href="#how">How it works</NavLink>
        <NavLink href="#pricing">Pricing</NavLink>
        <NavLink href="#faq">FAQ</NavLink>
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
        {authLoading ? (
          <div style={{ width: 100, height: 32 }} />
        ) : user ? (
          <Link
            href="/app"
            className="sm-cta"
            style={{
              padding: "0.5rem 1rem",
              borderRadius: 10,
              background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
              color: "#fff",
              fontSize: "0.85rem",
              fontWeight: 600,
              textDecoration: "none",
              boxShadow: "0 4px 18px rgba(79,70,229,0.35)",
            }}
          >
            Open app →
          </Link>
        ) : (
          <>
            <Link
              href="/login"
              style={{
                padding: "0.5rem 0.85rem",
                borderRadius: 10,
                color: "#cbd5e1",
                fontSize: "0.85rem",
                fontWeight: 500,
                textDecoration: "none",
              }}
            >
              Sign in
            </Link>
            <Link
              href="/login"
              className="sm-cta"
              style={{
                padding: "0.5rem 1rem",
                borderRadius: 10,
                background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
                color: "#fff",
                fontSize: "0.85rem",
                fontWeight: 600,
                textDecoration: "none",
                boxShadow: "0 4px 18px rgba(79,70,229,0.35)",
              }}
            >
              Get started
            </Link>
          </>
        )}
      </div>
    </nav>
  );
}

function NavLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      style={{
        display: "inline-block",
        padding: "0.5rem 0.85rem",
        borderRadius: 8,
        color: "#9ca3af",
        fontSize: "0.85rem",
        fontWeight: 500,
        textDecoration: "none",
        transition: "color 0.2s",
      }}
      onMouseEnter={(e) => (e.currentTarget.style.color = "#fff")}
      onMouseLeave={(e) => (e.currentTarget.style.color = "#9ca3af")}
    >
      {children}
    </a>
  );
}

function Logo() {
  return (
    <div
      style={{
        width: 32,
        height: 32,
        borderRadius: 9,
        background: "linear-gradient(135deg, #4f46e5, #a855f7)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontSize: "0.95rem",
        fontWeight: 800,
        color: "#fff",
        boxShadow: "0 6px 20px rgba(124,58,237,0.35)",
      }}
    >
      S
    </div>
  );
}

// ---------------------------------------------------------------------------
// Hero
// ---------------------------------------------------------------------------

function Hero({ ctaHref, ctaLabel }: { ctaHref: string; ctaLabel: string }) {
  return (
    <section
      style={{
        position: "relative",
        padding: "4.5rem 1.5rem 4rem",
        textAlign: "center",
        maxWidth: 1200,
        margin: "0 auto",
      }}
    >
      <Pill>
        <span
          style={{
            display: "inline-block",
            width: 6,
            height: 6,
            borderRadius: "50%",
            background: "#a78bfa",
            boxShadow: "0 0 10px #a78bfa",
            animation: "pulseDot 2s ease-in-out infinite",
          }}
        />
        <span style={{ color: "#ddd6fe" }}>AI-generated educational videos</span>
      </Pill>

      <h1
        className="sm-hero-h1"
        style={{
          fontSize: "5rem",
          fontWeight: 800,
          letterSpacing: "-0.045em",
          lineHeight: 1.0,
          margin: "1.5rem auto 1.25rem",
          maxWidth: 980,
        }}
      >
        <span
          style={{
            display: "block",
            background:
              "linear-gradient(135deg, #ffffff 0%, #e0e7ff 100%)",
            WebkitBackgroundClip: "text",
            WebkitTextFillColor: "transparent",
            backgroundClip: "text",
          }}
        >
          Visualize
        </span>
        <span
          style={{
            display: "block",
            background:
              "linear-gradient(135deg, #c4b5fd 0%, #818cf8 45%, #a855f7 100%)",
            WebkitBackgroundClip: "text",
            WebkitTextFillColor: "transparent",
            backgroundClip: "text",
          }}
        >
          The Unknown.
        </span>
      </h1>

      <p
        className="sm-hero-sub"
        style={{
          color: "#9ca3af",
          fontSize: "1.18rem",
          lineHeight: 1.6,
          maxWidth: 640,
          margin: "0 auto 2.25rem",
        }}
      >
        SketchMind turns any topic into a narrated Manim video — research,
        script, and animation, generated by an agent pipeline. Bundle them
        into a quiz-gated learning path you can actually finish.
      </p>

      <div
        style={{
          position: "relative",
          display: "inline-flex",
          marginBottom: "3rem",
        }}
      >
        {/* Aurora glow under the CTA pair */}
        <div
          aria-hidden
          className="sm-aurora-1"
          style={{
            position: "absolute",
            inset: -22,
            borderRadius: 28,
            background:
              "radial-gradient(ellipse at 20% 50%, rgba(244,114,182,0.40), transparent 60%), radial-gradient(ellipse at 80% 50%, rgba(124,58,237,0.55), transparent 60%)",
            filter: "blur(28px)",
            opacity: 0.75,
            pointerEvents: "none",
            zIndex: 0,
          }}
        />
        <div
          aria-hidden
          className="sm-aurora-2"
          style={{
            position: "absolute",
            inset: -22,
            borderRadius: 28,
            background:
              "radial-gradient(ellipse at 60% 50%, rgba(56,189,248,0.30), transparent 65%), radial-gradient(ellipse at 30% 50%, rgba(168,85,247,0.40), transparent 65%)",
            filter: "blur(34px)",
            opacity: 0.6,
            pointerEvents: "none",
            zIndex: 0,
          }}
        />
        <div
          style={{
            position: "relative",
            zIndex: 1,
            display: "flex",
            gap: "0.75rem",
            justifyContent: "center",
            flexWrap: "wrap",
          }}
        >
          <Link
            href={ctaHref}
            className="sm-cta"
            style={{
              padding: "0.95rem 1.7rem",
              borderRadius: 12,
              background: "linear-gradient(135deg, #4f46e5, #a855f7)",
              color: "#fff",
              fontSize: "0.9rem",
              fontWeight: 700,
              letterSpacing: "0.04em",
              textTransform: "uppercase",
              textDecoration: "none",
              boxShadow: "0 10px 32px rgba(124,58,237,0.5)",
              display: "inline-flex",
              alignItems: "center",
              gap: "0.5rem",
            }}
          >
            <span>{ctaLabel}</span>
            <span aria-hidden>→</span>
          </Link>
          <a
            href="#how"
            className="sm-cta"
            style={{
              padding: "0.95rem 1.6rem",
              borderRadius: 12,
              background: "rgba(10,10,28,0.6)",
              color: "#e5e7eb",
              fontSize: "0.9rem",
              fontWeight: 600,
              textDecoration: "none",
              border: "1px solid rgba(167,139,250,0.25)",
              backdropFilter: "blur(12px)",
            }}
          >
            See how it works
          </a>
        </div>
      </div>

      <HeroPreview ctaHref={ctaHref} />
    </section>
  );
}

function Pill({ children }: { children: React.ReactNode }) {
  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "0.5rem",
        padding: "0.4rem 0.95rem",
        borderRadius: 999,
        background: "rgba(124,58,237,0.10)",
        border: "1px solid rgba(167,139,250,0.25)",
        fontSize: "0.78rem",
        fontWeight: 600,
        letterSpacing: "0.02em",
        backdropFilter: "blur(6px)",
      }}
    >
      {children}
    </div>
  );
}

// Pipeline cycles through these stages while a topic is "being generated".
// Total cycle ≈ 12s: type topic → researching → scripting → rendering → done → reset.
const PREVIEW_TOPICS = [
  "How does the Fourier transform work?",
  "Why does backpropagation actually learn?",
  "What is the Pythagorean theorem?",
  "How does DNA replicate itself?",
];

const PIPELINE_STAGES = ["Researching", "Scripting", "Rendering", "Done"] as const;

function HeroPreview({ ctaHref }: { ctaHref: string }) {
  // Rotating topic, typewritten character-by-character.
  const [topicIdx, setTopicIdx] = useState(0);
  const [typed, setTyped] = useState("");
  const [stageIdx, setStageIdx] = useState(0); // 0..3 (Done = 3)

  // Typewriter: type the current topic, then trigger the pipeline cycle.
  useEffect(() => {
    const target = PREVIEW_TOPICS[topicIdx];
    if (typed.length < target.length) {
      const t = setTimeout(() => setTyped(target.slice(0, typed.length + 1)), 38);
      return () => clearTimeout(t);
    }
    // Once typed, kick off the pipeline cycle.
    setStageIdx(0);
    const stageTimers = [
      setTimeout(() => setStageIdx(1), 1400),
      setTimeout(() => setStageIdx(2), 2800),
      setTimeout(() => setStageIdx(3), 4400),
      // Hold "Done" briefly, then advance to next topic.
      setTimeout(() => {
        setTyped("");
        setTopicIdx((i) => (i + 1) % PREVIEW_TOPICS.length);
      }, 6200),
    ];
    return () => stageTimers.forEach(clearTimeout);
  }, [typed, topicIdx]);

  return (
    <Link
      href={ctaHref}
      aria-label="Open the studio"
      className="sm-hero-preview"
      style={{
        display: "block",
        position: "relative",
        maxWidth: 980,
        margin: "0 auto",
        borderRadius: 22,
        padding: 1,
        background:
          "linear-gradient(135deg, rgba(167,139,250,0.55), rgba(56,189,248,0.25), rgba(167,139,250,0.05))",
        boxShadow: "0 30px 80px rgba(79,70,229,0.25), 0 10px 30px rgba(0,0,0,0.5)",
        animation: "fadeUp 0.6s ease both",
        textDecoration: "none",
        transition: "transform 0.25s ease, box-shadow 0.25s ease",
      }}
    >
      <div
        style={{
          borderRadius: 21,
          background: "linear-gradient(180deg, #0b0b22 0%, #07071a 100%)",
          overflow: "hidden",
        }}
      >
        {/* Window chrome */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.4rem",
            padding: "0.7rem 0.95rem",
            borderBottom: "1px solid rgba(255,255,255,0.05)",
          }}
        >
          <span style={{ width: 11, height: 11, borderRadius: "50%", background: "#ef4444aa" }} />
          <span style={{ width: 11, height: 11, borderRadius: "50%", background: "#f59e0baa" }} />
          <span style={{ width: 11, height: 11, borderRadius: "50%", background: "#22c55eaa" }} />
          <span
            style={{
              marginLeft: "1rem",
              fontSize: "0.75rem",
              color: "#6b7280",
              fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
            }}
          >
            sketchmind.app /app
          </span>
        </div>

        <div style={{ padding: "2.5rem 1.5rem 2.25rem" }}>
          {/* Animated input + generate */}
          <div
            style={{
              display: "flex",
              gap: "0.5rem",
              maxWidth: 640,
              margin: "0 auto 1.75rem",
            }}
          >
            <div
              style={{
                flex: 1,
                padding: "0.85rem 1.1rem",
                borderRadius: 12,
                border: "1px solid rgba(167,139,250,0.4)",
                background: "rgba(255,255,255,0.04)",
                color: "#e5e7eb",
                fontSize: "0.9rem",
                textAlign: "left",
                boxShadow: "0 0 0 3px rgba(124,58,237,0.12)",
                minHeight: "1.1rem",
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "clip",
              }}
            >
              {typed || " "}
              <span
                aria-hidden
                style={{
                  display: "inline-block",
                  width: 2,
                  height: "1em",
                  marginLeft: 2,
                  verticalAlign: "-0.15em",
                  background: "#a78bfa",
                  animation: "blinkCaret 0.9s step-end infinite",
                }}
              />
            </div>
            <div
              style={{
                padding: "0.85rem 1.4rem",
                borderRadius: 12,
                background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
                color: "#fff",
                fontSize: "0.9rem",
                fontWeight: 600,
                boxShadow: "0 4px 18px rgba(79,70,229,0.4)",
                whiteSpace: "nowrap",
              }}
            >
              Generate
            </div>
          </div>

          {/* Pipeline pills — animate via stageIdx */}
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              gap: "0.5rem",
              flexWrap: "wrap",
              marginBottom: "1.75rem",
            }}
          >
            {PIPELINE_STAGES.slice(0, 3).map((label, i) => {
              const isDone = stageIdx > i;
              const isActive = stageIdx === i;
              return (
                <div
                  key={label}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.5rem",
                    padding: "0.4rem 0.85rem",
                    borderRadius: 8,
                    background: isActive
                      ? "rgba(124,58,237,0.15)"
                      : isDone
                        ? "rgba(34,197,94,0.10)"
                        : "rgba(255,255,255,0.03)",
                    border: `1px solid ${
                      isActive
                        ? "rgba(167,139,250,0.35)"
                        : isDone
                          ? "rgba(34,197,94,0.25)"
                          : "rgba(255,255,255,0.06)"
                    }`,
                    fontSize: "0.78rem",
                    color: isActive ? "#c4b5fd" : isDone ? "#86efac" : "#6b7280",
                    fontWeight: 600,
                    transition: "all 0.3s ease",
                  }}
                >
                  <span
                    style={{
                      width: 6,
                      height: 6,
                      borderRadius: "50%",
                      background: isActive ? "#a78bfa" : isDone ? "#22c55e" : "#4b5563",
                      boxShadow: isActive ? "0 0 10px #a78bfa" : "none",
                      animation: isActive ? "pulseDot 1.6s ease-in-out infinite" : "none",
                    }}
                  />
                  {label}
                </div>
              );
            })}
          </div>

          {/* Render canvas — replaces the static video tiles. Shows a
              "manim-style" SVG that draws a sine wave + axes as the
              rendering stage advances, then reveals a finished frame. */}
          <div
            style={{
              maxWidth: 740,
              margin: "0 auto",
              borderRadius: 14,
              border: "1px solid rgba(255,255,255,0.06)",
              background: "rgba(255,255,255,0.02)",
              overflow: "hidden",
            }}
          >
            <div
              style={{
                aspectRatio: "16 / 9",
                position: "relative",
                background:
                  "radial-gradient(ellipse at 30% 30%, rgba(124,58,237,0.18), transparent 60%), radial-gradient(ellipse at 80% 70%, rgba(56,189,248,0.14), transparent 60%), #0a0a1f",
              }}
            >
              <RenderCanvas stageIdx={stageIdx} />
              {/* Soft scanline overlay for "video" feel */}
              <div
                aria-hidden
                style={{
                  position: "absolute",
                  inset: 0,
                  backgroundImage:
                    "repeating-linear-gradient(0deg, rgba(255,255,255,0.02) 0 1px, transparent 1px 3px)",
                  pointerEvents: "none",
                  opacity: 0.5,
                }}
              />
            </div>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.6rem",
                padding: "0.75rem 0.95rem",
                borderTop: "1px solid rgba(255,255,255,0.05)",
              }}
            >
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: "50%",
                  background: "linear-gradient(135deg, #4f46e5, #a855f7)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                <span style={{ fontSize: "0.7rem", color: "#fff", marginLeft: 2 }}>▶</span>
              </div>
              <div
                style={{
                  flex: 1,
                  fontSize: "0.82rem",
                  fontWeight: 600,
                  color: "#e5e7eb",
                  textAlign: "left",
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {PREVIEW_TOPICS[topicIdx]}
              </div>
              <span
                style={{
                  fontSize: "0.72rem",
                  fontWeight: 600,
                  color: "#a78bfa",
                  letterSpacing: "0.06em",
                  whiteSpace: "nowrap",
                }}
              >
                {stageIdx === 3 ? "Ready · click to try →" : "Generating…"}
              </span>
            </div>
          </div>
        </div>
      </div>
    </Link>
  );
}

// Simple SVG that "draws" a sine-wave explainer as the pipeline stages advance.
// Pure visual — no real data — but signals the manim-style animation pipeline.
function RenderCanvas({ stageIdx }: { stageIdx: number }) {
  // Reveal progressively: axes appear at stage 1+, curve at 2+, dot+label at 3.
  const showAxes = stageIdx >= 1;
  const showCurve = stageIdx >= 2;
  const showDone = stageIdx >= 3;
  return (
    <svg
      viewBox="0 0 400 225"
      preserveAspectRatio="xMidYMid meet"
      style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
      aria-hidden
    >
      {/* Axes */}
      <g
        style={{
          opacity: showAxes ? 1 : 0,
          transition: "opacity 0.5s ease",
        }}
      >
        <line x1="40" y1="180" x2="370" y2="180" stroke="rgba(255,255,255,0.35)" strokeWidth="1.2" />
        <line x1="40" y1="40" x2="40" y2="180" stroke="rgba(255,255,255,0.35)" strokeWidth="1.2" />
        <text x="372" y="184" fontSize="9" fill="rgba(255,255,255,0.55)" fontFamily="ui-monospace, monospace">x</text>
        <text x="32" y="36" fontSize="9" fill="rgba(255,255,255,0.55)" fontFamily="ui-monospace, monospace">y</text>
      </g>

      {/* Sine curve — drawn via stroke-dasharray when curve becomes visible */}
      <path
        d="M 40 110 Q 90 30 140 110 T 240 110 T 340 110"
        fill="none"
        stroke="url(#smCurveGrad)"
        strokeWidth="2.4"
        strokeLinecap="round"
        style={{
          strokeDasharray: 600,
          strokeDashoffset: showCurve ? 0 : 600,
          transition: "stroke-dashoffset 1.4s ease",
          filter: "drop-shadow(0 0 6px rgba(167,139,250,0.5))",
        }}
      />

      {/* Moving dot on the curve once "Done" */}
      {showDone && (
        <circle
          r="5"
          fill="#fff"
          style={{ filter: "drop-shadow(0 0 6px #fff)" }}
        >
          <animateMotion
            dur="3s"
            repeatCount="indefinite"
            path="M 40 110 Q 90 30 140 110 T 240 110 T 340 110"
          />
        </circle>
      )}

      {/* Title label that fades in on Done */}
      <text
        x="200"
        y="210"
        textAnchor="middle"
        fontSize="11"
        fontFamily="ui-sans-serif, system-ui"
        fill="rgba(255,255,255,0.7)"
        style={{ opacity: showDone ? 1 : 0, transition: "opacity 0.5s ease" }}
      >
        animated by SketchMind
      </text>

      <defs>
        <linearGradient id="smCurveGrad" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stopColor="#818cf8" />
          <stop offset="50%" stopColor="#c4b5fd" />
          <stop offset="100%" stopColor="#38bdf8" />
        </linearGradient>
      </defs>
    </svg>
  );
}

// ---------------------------------------------------------------------------
// Tech "powered by" strip
// ---------------------------------------------------------------------------

function TechStrip() {
  return (
    <section
      style={{
        maxWidth: 1100,
        margin: "0 auto",
        padding: "0.5rem 1.5rem 3rem",
        textAlign: "center",
      }}
    >
      <div
        style={{
          fontSize: "0.72rem",
          fontWeight: 700,
          color: "#6b7280",
          letterSpacing: "0.18em",
          textTransform: "uppercase",
          marginBottom: "1.25rem",
        }}
      >
        Built on
      </div>
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "center",
          gap: "2.25rem",
          rowGap: "1rem",
        }}
      >
        {TECH.map((label) => (
          <span
            key={label}
            style={{
              fontSize: "0.95rem",
              fontWeight: 600,
              color: "#9ca3af",
              letterSpacing: "-0.01em",
              opacity: 0.8,
            }}
          >
            {label}
          </span>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Trust / stats strip
// ---------------------------------------------------------------------------

function TrustStrip() {
  const stats = [
    { v: "3–6 min", l: "Avg time per video" },
    { v: "Manim", l: "Same engine as 3Blue1Brown" },
    { v: "5-Q quiz", l: "Between every topic" },
    { v: "Parallel", l: "Subtopics render together" },
  ];
  return (
    <section
      style={{
        maxWidth: 1100,
        margin: "0 auto",
        padding: "0 1.5rem 4rem",
      }}
    >
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
          gap: "1px",
          background: "rgba(255,255,255,0.06)",
          border: "1px solid rgba(255,255,255,0.06)",
          borderRadius: 16,
          overflow: "hidden",
        }}
      >
        {stats.map((s) => (
          <div
            key={s.l}
            style={{
              padding: "1.5rem 1rem",
              textAlign: "center",
              background: "rgba(10,10,30,0.6)",
              backdropFilter: "blur(6px)",
            }}
          >
            <div
              style={{
                fontSize: "1.5rem",
                fontWeight: 800,
                background: "linear-gradient(135deg,#fff,#c4b5fd)",
                WebkitBackgroundClip: "text",
                WebkitTextFillColor: "transparent",
                backgroundClip: "text",
                letterSpacing: "-0.02em",
                marginBottom: 4,
              }}
            >
              {s.v}
            </div>
            <div style={{ color: "#9ca3af", fontSize: "0.78rem", fontWeight: 500 }}>
              {s.l}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Section: Feature split — two side-by-side cards making the two product
// surfaces (single videos vs. learning paths) obviously separate. Surfaces
// the right CTA per auth state so unauthenticated visitors go to /login
// (where they sign in once and bounce to /app), while signed-in users jump
// straight into the feature.
// ---------------------------------------------------------------------------

function SectionFeatureSplit({ isAuthed }: { isAuthed: boolean }) {
  const cards = [
    {
      eyebrow: "Educational videos",
      title: "Drop a topic. Get a narrated explainer.",
      body:
        "One topic in, one polished 60–90s Manim video out. Best when you have a single question and want a visual answer fast.",
      ctaLabel: isAuthed ? "Open the studio" : "Try it free",
      ctaHref: isAuthed ? "/app" : "/login",
      icon: "play",
      accent: "linear-gradient(135deg, rgba(79,70,229,0.22), rgba(168,85,247,0.18))",
      border: "rgba(167,139,250,0.45)",
    },
    {
      eyebrow: "Learning paths",
      title: "Build a syllabus you can actually finish.",
      body:
        "Pick a broad subject and SketchMind designs an ordered, multi-topic curriculum — each video unlocked by passing a quick quiz on the previous one.",
      ctaLabel: isAuthed ? "Browse my paths" : "See how paths work",
      ctaHref: isAuthed ? "/paths" : "/login",
      icon: "path",
      accent: "linear-gradient(135deg, rgba(56,189,248,0.18), rgba(124,58,237,0.18))",
      border: "rgba(125,211,252,0.35)",
    },
  ];

  return (
    <section
      style={{
        padding: "1rem 1.5rem 4rem",
        maxWidth: 1200,
        margin: "0 auto",
      }}
    >
      <SectionHeader
        eyebrow="Two ways to learn"
        title="One topic — or a whole syllabus."
        subtitle="Pick the surface that matches what you're learning today. Both run the same agent pipeline; only the structure differs."
      />

      <div
        className="sm-split-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: "1.25rem",
          marginTop: "2.75rem",
        }}
      >
        {cards.map((c) => (
          <div
            key={c.title}
            className="sm-card"
            style={{
              position: "relative",
              padding: "2rem 1.85rem 1.85rem",
              borderRadius: 20,
              border: `1px solid ${c.border}`,
              background: c.accent,
              backdropFilter: "blur(10px)",
              display: "flex",
              flexDirection: "column",
              gap: "1rem",
              overflow: "hidden",
            }}
          >
            <div
              aria-hidden
              style={{
                position: "absolute",
                top: -80,
                right: -80,
                width: 220,
                height: 220,
                borderRadius: "50%",
                background:
                  "radial-gradient(circle, rgba(167,139,250,0.18) 0%, transparent 70%)",
                pointerEvents: "none",
              }}
            />
            <FeatureIcon name={c.icon} />
            <div
              style={{
                fontSize: "0.74rem",
                fontWeight: 700,
                color: "#a78bfa",
                letterSpacing: "0.14em",
                textTransform: "uppercase",
              }}
            >
              {c.eyebrow}
            </div>
            <h3
              style={{
                fontSize: "1.45rem",
                fontWeight: 700,
                margin: 0,
                color: "#fff",
                letterSpacing: "-0.02em",
                lineHeight: 1.15,
              }}
            >
              {c.title}
            </h3>
            <p
              style={{
                color: "#cbd5e1",
                fontSize: "0.95rem",
                lineHeight: 1.6,
                margin: 0,
              }}
            >
              {c.body}
            </p>
            <Link
              href={c.ctaHref}
              className="sm-cta"
              style={{
                marginTop: "auto",
                alignSelf: "flex-start",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.45rem",
                padding: "0.7rem 1.25rem",
                borderRadius: 10,
                background: "linear-gradient(135deg, #4f46e5, #a855f7)",
                color: "#fff",
                fontSize: "0.82rem",
                fontWeight: 700,
                letterSpacing: "0.04em",
                textTransform: "uppercase",
                textDecoration: "none",
                boxShadow: "0 8px 24px rgba(124,58,237,0.4)",
              }}
            >
              <span>{c.ctaLabel}</span>
              <span aria-hidden>→</span>
            </Link>
          </div>
        ))}
      </div>

      <style>{`
        @media (max-width: 720px) {
          .sm-split-grid { grid-template-columns: 1fr !important; }
        }
      `}</style>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Section: How it works
// ---------------------------------------------------------------------------

function SectionHowItWorks() {
  return (
    <section id="how" style={{ padding: "5rem 1.5rem 3rem", maxWidth: 1200, margin: "0 auto" }}>
      <SectionHeader
        eyebrow="How it works"
        title="From topic to video in three steps"
        subtitle="A coordinated agent pipeline. You type one line. The agents handle research, scripting, animation code, and rendering — and retry their own mistakes."
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
          gap: "1.25rem",
          marginTop: "2.75rem",
        }}
      >
        {STEPS.map((s, i) => (
          <div
            key={s.n}
            className="sm-card"
            style={{
              padding: "1.85rem 1.6rem",
              borderRadius: 18,
              border: "1px solid rgba(255,255,255,0.08)",
              background:
                "linear-gradient(180deg, rgba(20,20,45,0.6) 0%, rgba(10,10,30,0.4) 100%)",
              backdropFilter: "blur(8px)",
              position: "relative",
              overflow: "hidden",
            }}
          >
            <div
              aria-hidden
              style={{
                position: "absolute",
                top: -50,
                right: -50,
                width: 160,
                height: 160,
                borderRadius: "50%",
                background:
                  "radial-gradient(circle, rgba(124,58,237,0.14) 0%, transparent 70%)",
                pointerEvents: "none",
              }}
            />
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "1.05rem",
              }}
            >
              <div
                style={{
                  fontSize: "0.78rem",
                  fontWeight: 700,
                  color: "#a78bfa",
                  letterSpacing: "0.12em",
                }}
              >
                STEP {s.n}
              </div>
              <div
                style={{
                  width: 32,
                  height: 32,
                  borderRadius: 9,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  background:
                    "linear-gradient(135deg, rgba(79,70,229,0.3), rgba(168,85,247,0.3))",
                  border: "1px solid rgba(167,139,250,0.3)",
                  color: "#c4b5fd",
                  fontSize: "0.85rem",
                  fontWeight: 700,
                }}
              >
                {i + 1}
              </div>
            </div>
            <h3
              style={{
                fontSize: "1.3rem",
                fontWeight: 700,
                margin: "0 0 0.65rem",
                color: "#fff",
                letterSpacing: "-0.01em",
              }}
            >
              {s.title}
            </h3>
            <p style={{ color: "#9ca3af", fontSize: "0.93rem", lineHeight: 1.6, margin: 0 }}>
              {s.body}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Section: Features
// ---------------------------------------------------------------------------

function SectionFeatures() {
  return (
    <section id="features" style={{ padding: "5rem 1.5rem 3rem", maxWidth: 1200, margin: "0 auto" }}>
      <SectionHeader
        eyebrow="Why SketchMind"
        title="Everything you need to actually learn the thing"
        subtitle="Single-shot videos when you have a question. Structured paths with quizzes when you mean it."
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
          gap: "1rem",
          marginTop: "2.75rem",
        }}
      >
        {FEATURES.map((f) => (
          <div
            key={f.title}
            className="sm-card"
            style={{
              padding: "1.6rem 1.5rem",
              borderRadius: 16,
              border: "1px solid rgba(255,255,255,0.07)",
              background: "rgba(15,15,35,0.5)",
              backdropFilter: "blur(8px)",
            }}
          >
            <FeatureIcon name={f.icon} />
            <h3
              style={{
                fontSize: "1.05rem",
                fontWeight: 700,
                margin: "0 0 0.5rem",
                color: "#fff",
              }}
            >
              {f.title}
            </h3>
            <p style={{ color: "#9ca3af", fontSize: "0.9rem", lineHeight: 1.55, margin: 0 }}>
              {f.body}
            </p>
          </div>
        ))}
      </div>
    </section>
  );
}

function FeatureIcon({ name }: { name: string }) {
  return (
    <div
      style={{
        width: 42,
        height: 42,
        borderRadius: 11,
        background:
          "linear-gradient(135deg, rgba(79,70,229,0.4), rgba(168,85,247,0.4))",
        border: "1px solid rgba(167,139,250,0.35)",
        marginBottom: "1rem",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        color: "#ddd6fe",
      }}
    >
      <Icon name={name} />
    </div>
  );
}

function Icon({ name }: { name: string }) {
  // 20×20 inline SVGs. stroke="currentColor" so they pick up the wrapper color.
  const common = {
    width: 20,
    height: 20,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 2,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };
  switch (name) {
    case "play":
      return (
        <svg {...common}>
          <polygon points="5 3 19 12 5 21 5 3" />
        </svg>
      );
    case "path":
      return (
        <svg {...common}>
          <circle cx="6" cy="6" r="2" />
          <circle cx="6" cy="18" r="2" />
          <circle cx="18" cy="12" r="2" />
          <path d="M8 6h6a4 4 0 014 4v0a4 4 0 01-4 4H8" />
        </svg>
      );
    case "quiz":
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="10" />
          <path d="M9.09 9a3 3 0 015.83 1c0 2-3 3-3 3" />
          <line x1="12" y1="17" x2="12.01" y2="17" />
        </svg>
      );
    case "manim":
      return (
        <svg {...common}>
          <rect x="3" y="3" width="18" height="18" rx="3" />
          <path d="M7 14c2-3 4-3 5 0s3 3 5 0" />
        </svg>
      );
    case "cache":
      return (
        <svg {...common}>
          <ellipse cx="12" cy="5" rx="9" ry="3" />
          <path d="M3 5v14a9 3 0 0018 0V5" />
          <path d="M3 12a9 3 0 0018 0" />
        </svg>
      );
    case "library":
      return (
        <svg {...common}>
          <path d="M4 19.5A2.5 2.5 0 016.5 17H20" />
          <path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z" />
        </svg>
      );
    case "check":
      return (
        <svg {...common}>
          <polyline points="20 6 9 17 4 12" />
        </svg>
      );
    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Section: Use cases
// ---------------------------------------------------------------------------

function SectionUseCases() {
  return (
    <section style={{ padding: "5rem 1.5rem 3rem", maxWidth: 1200, margin: "0 auto" }}>
      <SectionHeader
        eyebrow="What you can build"
        title="If it's teachable, SketchMind can animate it"
        subtitle="A few things people generate. The actual list is whatever you can type."
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
          gap: "1rem",
          marginTop: "2.75rem",
        }}
      >
        {USE_CASES.map((cat) => (
          <div
            key={cat.title}
            className="sm-card"
            style={{
              padding: "1.5rem 1.4rem",
              borderRadius: 16,
              border: "1px solid rgba(255,255,255,0.08)",
              background:
                "linear-gradient(180deg, rgba(15,15,35,0.65) 0%, rgba(10,10,28,0.55) 100%)",
              backdropFilter: "blur(8px)",
            }}
          >
            <h3
              style={{
                fontSize: "1.02rem",
                fontWeight: 700,
                color: "#fff",
                margin: "0 0 0.85rem",
                letterSpacing: "-0.01em",
              }}
            >
              {cat.title}
            </h3>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
              {cat.items.map((item) => (
                <span
                  key={item}
                  style={{
                    padding: "0.3rem 0.75rem",
                    borderRadius: 999,
                    border: "1px solid rgba(255,255,255,0.08)",
                    background: "rgba(124,58,237,0.08)",
                    color: "#c4b5fd",
                    fontSize: "0.78rem",
                    fontWeight: 500,
                  }}
                >
                  {item}
                </span>
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Section: Pricing
// ---------------------------------------------------------------------------

function SectionPricing() {
  return (
    <section id="pricing" style={{ padding: "5rem 1.5rem 3rem", maxWidth: 1200, margin: "0 auto" }}>
      <SectionHeader
        eyebrow="Pricing"
        title="Start free. Upgrade when you outgrow it."
        subtitle="Free covers everything. Pro is in private beta — join the waitlist and we'll email you when it opens."
      />

      <div
        className="sm-pricing-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(3, 1fr)",
          gap: "1.25rem",
          marginTop: "2.75rem",
        }}
      >
        {PRICING.map((plan) => (
          <div
            key={plan.tier}
            className="sm-card"
            style={{
              position: "relative",
              padding: "2rem 1.75rem 1.85rem",
              borderRadius: 20,
              border: plan.highlight
                ? "1px solid rgba(167,139,250,0.55)"
                : "1px solid rgba(255,255,255,0.08)",
              background: plan.highlight
                ? "linear-gradient(180deg, rgba(79,70,229,0.18) 0%, rgba(15,15,40,0.85) 100%)"
                : "rgba(15,15,35,0.55)",
              backdropFilter: "blur(8px)",
              boxShadow: plan.highlight
                ? "0 18px 60px rgba(79,70,229,0.25)"
                : "none",
              display: "flex",
              flexDirection: "column",
            }}
          >
            {plan.highlight && (
              <span
                style={{
                  position: "absolute",
                  top: -12,
                  left: "50%",
                  transform: "translateX(-50%)",
                  padding: "0.3rem 0.85rem",
                  borderRadius: 999,
                  background: "linear-gradient(135deg, #4f46e5, #a855f7)",
                  color: "#fff",
                  fontSize: "0.7rem",
                  fontWeight: 700,
                  letterSpacing: "0.08em",
                  textTransform: "uppercase",
                  boxShadow: "0 6px 20px rgba(124,58,237,0.5)",
                }}
              >
                Coming Soon
              </span>
            )}

            <div style={{ marginBottom: "1.25rem" }}>
              <div
                style={{
                  fontSize: "0.78rem",
                  fontWeight: 700,
                  color: "#a78bfa",
                  letterSpacing: "0.12em",
                  textTransform: "uppercase",
                  marginBottom: "0.6rem",
                }}
              >
                {plan.tier}
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: "0.5rem" }}>
                <span
                  style={{
                    fontSize: "2.6rem",
                    fontWeight: 800,
                    letterSpacing: "-0.03em",
                    color: "#fff",
                    lineHeight: 1,
                  }}
                >
                  {plan.price}
                </span>
                <span style={{ color: "#6b7280", fontSize: "0.85rem", fontWeight: 500 }}>
                  / {plan.cadence}
                </span>
              </div>
              <p
                style={{
                  color: "#9ca3af",
                  fontSize: "0.88rem",
                  lineHeight: 1.55,
                  margin: "0.85rem 0 0",
                }}
              >
                {plan.tagline}
              </p>
            </div>

            <ul style={{ listStyle: "none", padding: 0, margin: "0 0 1.5rem", flex: 1 }}>
              {plan.features.map((feat) => (
                <li
                  key={feat}
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: "0.6rem",
                    padding: "0.45rem 0",
                    fontSize: "0.88rem",
                    color: "#cbd5e1",
                  }}
                >
                  <span
                    style={{
                      flexShrink: 0,
                      marginTop: 1,
                      color: plan.highlight ? "#a78bfa" : "#22c55e",
                    }}
                  >
                    <Icon name="check" />
                  </span>
                  <span>{feat}</span>
                </li>
              ))}
            </ul>

            <Link
              href={plan.cta.href}
              className="sm-cta"
              style={{
                display: "block",
                textAlign: "center",
                padding: "0.85rem 1.25rem",
                borderRadius: 12,
                background: plan.highlight
                  ? "linear-gradient(135deg, #4f46e5, #7c3aed)"
                  : "rgba(255,255,255,0.06)",
                color: plan.highlight ? "#fff" : "#e5e7eb",
                fontSize: "0.9rem",
                fontWeight: 600,
                textDecoration: "none",
                border: plan.highlight
                  ? "none"
                  : "1px solid rgba(255,255,255,0.1)",
                boxShadow: plan.highlight
                  ? "0 8px 24px rgba(124,58,237,0.45)"
                  : "none",
              }}
            >
              {plan.cta.label}
            </Link>
          </div>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Section: FAQ
// ---------------------------------------------------------------------------

function SectionFaq() {
  return (
    <section id="faq" style={{ padding: "5rem 1.5rem 3rem", maxWidth: 820, margin: "0 auto" }}>
      <SectionHeader
        eyebrow="FAQ"
        title="Common questions"
        subtitle="If something's missing, sign in and try it — most answers come from one generation."
      />

      <div style={{ marginTop: "2.75rem", display: "flex", flexDirection: "column", gap: "0.6rem" }}>
        {FAQ.map((item) => (
          <details
            key={item.q}
            className="sm-faq"
            style={{
              padding: "1rem 1.25rem",
              borderRadius: 14,
              border: "1px solid rgba(255,255,255,0.08)",
              background: "rgba(15,15,35,0.5)",
              backdropFilter: "blur(8px)",
            }}
          >
            <summary
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "1rem",
                fontWeight: 600,
                color: "#e5e7eb",
                fontSize: "0.97rem",
              }}
            >
              <span>{item.q}</span>
              <span
                className="sm-faq-icon"
                aria-hidden
                style={{
                  flexShrink: 0,
                  width: 24,
                  height: 24,
                  borderRadius: 7,
                  border: "1px solid rgba(255,255,255,0.12)",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: "0.85rem",
                  color: "#a5b4fc",
                  transition: "transform 0.25s ease",
                }}
              >
                +
              </span>
            </summary>
            <p
              style={{
                color: "#9ca3af",
                fontSize: "0.9rem",
                lineHeight: 1.65,
                margin: "0.85rem 0 0",
              }}
            >
              {item.a}
            </p>
          </details>
        ))}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------------
// Final CTA + Footer
// ---------------------------------------------------------------------------

function FinalCta({ ctaHref, ctaLabel }: { ctaHref: string; ctaLabel: string }) {
  return (
    <section style={{ padding: "4rem 1.5rem 5rem", maxWidth: 1100, margin: "0 auto" }}>
      <div
        style={{
          position: "relative",
          padding: "3.75rem 1.5rem",
          borderRadius: 24,
          textAlign: "center",
          overflow: "hidden",
          border: "1px solid rgba(167,139,250,0.25)",
          background:
            "linear-gradient(135deg, rgba(79,70,229,0.18), rgba(124,58,237,0.12), rgba(56,189,248,0.10))",
        }}
      >
        <div
          aria-hidden
          style={{
            position: "absolute",
            top: -120,
            left: "50%",
            transform: "translateX(-50%)",
            width: 700,
            height: 400,
            borderRadius: "50%",
            background:
              "radial-gradient(circle, rgba(124,58,237,0.35) 0%, transparent 70%)",
            filter: "blur(60px)",
            pointerEvents: "none",
          }}
        />
        <div style={{ position: "relative", zIndex: 1 }}>
          <h2
            className="sm-section-h"
            style={{
              fontSize: "2.6rem",
              fontWeight: 800,
              letterSpacing: "-0.025em",
              margin: "0 0 1rem",
              background: "linear-gradient(135deg,#fff,#c4b5fd)",
              WebkitBackgroundClip: "text",
              WebkitTextFillColor: "transparent",
              backgroundClip: "text",
            }}
          >
            Stop reading. Start watching.
          </h2>
          <p
            style={{
              color: "#cbd5e1",
              fontSize: "1.05rem",
              maxWidth: 560,
              margin: "0 auto 2rem",
              lineHeight: 1.6,
            }}
          >
            Sign in with Google. Five free videos, two free learning paths,
            zero credit cards. One topic away from your first animated explainer.
          </p>
          <Link
            href={ctaHref}
            className="sm-cta"
            style={{
              display: "inline-block",
              padding: "1rem 2rem",
              borderRadius: 12,
              background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
              color: "#fff",
              fontSize: "1rem",
              fontWeight: 600,
              textDecoration: "none",
              boxShadow: "0 12px 40px rgba(124,58,237,0.5)",
            }}
          >
            {ctaLabel} →
          </Link>
        </div>
      </div>
    </section>
  );
}

function Footer() {
  return (
    <footer
      style={{
        position: "relative",
        zIndex: 1,
        borderTop: "1px solid rgba(255,255,255,0.06)",
        padding: "3rem 1.5rem 2.5rem",
      }}
    >
      <div
        style={{
          maxWidth: 1200,
          margin: "0 auto",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
          gap: "2rem 1.5rem",
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", marginBottom: "0.75rem" }}>
            <Logo />
            <span style={{ fontSize: "1.05rem", fontWeight: 700, color: "#fff" }}>SketchMind</span>
          </div>
          <p style={{ color: "#6b7280", fontSize: "0.82rem", lineHeight: 1.55, margin: 0, maxWidth: 240 }}>
            AI-generated educational videos. Topic in, lesson out.
          </p>
        </div>

        <FooterCol title="Product">
          <FooterLink href="#features">Features</FooterLink>
          <FooterLink href="#how">How it works</FooterLink>
          <FooterLink href="#pricing">Pricing</FooterLink>
          <FooterLink href="#faq">FAQ</FooterLink>
        </FooterCol>

        <FooterCol title="App">
          <FooterLink href="/login">Sign in</FooterLink>
          <FooterLink href="/app">Open app</FooterLink>
          <FooterLink href="/paths">Learning paths</FooterLink>
        </FooterCol>

        <FooterCol title="Company">
          <FooterLink href="mailto:hello@sketchmind.app">Contact</FooterLink>
          <FooterLink href="#pricing">Join waitlist</FooterLink>
        </FooterCol>
      </div>

      <div
        style={{
          maxWidth: 1200,
          margin: "2.5rem auto 0",
          paddingTop: "1.5rem",
          borderTop: "1px solid rgba(255,255,255,0.05)",
          display: "flex",
          flexWrap: "wrap",
          gap: "0.75rem",
          justifyContent: "space-between",
          color: "#6b7280",
          fontSize: "0.8rem",
        }}
      >
        <span>© {new Date().getFullYear()} SketchMind. All rights reserved.</span>
        <span>Built with Manim, Gemini, and Next.js.</span>
      </div>
    </footer>
  );
}

function FooterCol({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <div
        style={{
          fontSize: "0.72rem",
          fontWeight: 700,
          color: "#9ca3af",
          letterSpacing: "0.12em",
          textTransform: "uppercase",
          marginBottom: "0.85rem",
        }}
      >
        {title}
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: "0.55rem" }}>
        {children}
      </div>
    </div>
  );
}

function FooterLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      style={{ color: "#cbd5e1", fontSize: "0.85rem", textDecoration: "none" }}
      onMouseEnter={(e) => (e.currentTarget.style.color = "#fff")}
      onMouseLeave={(e) => (e.currentTarget.style.color = "#cbd5e1")}
    >
      {children}
    </a>
  );
}

// ---------------------------------------------------------------------------
// Shared section header
// ---------------------------------------------------------------------------

function SectionHeader({
  eyebrow,
  title,
  subtitle,
}: {
  eyebrow: string;
  title: string;
  subtitle: string;
}) {
  return (
    <div style={{ textAlign: "center", maxWidth: 700, margin: "0 auto" }}>
      <div
        style={{
          fontSize: "0.78rem",
          fontWeight: 700,
          color: "#a78bfa",
          letterSpacing: "0.14em",
          marginBottom: "0.85rem",
          textTransform: "uppercase",
        }}
      >
        {eyebrow}
      </div>
      <h2
        className="sm-section-h"
        style={{
          fontSize: "2.6rem",
          fontWeight: 800,
          letterSpacing: "-0.025em",
          lineHeight: 1.1,
          margin: "0 0 1rem",
          color: "#fff",
        }}
      >
        {title}
      </h2>
      <p style={{ color: "#9ca3af", fontSize: "1.02rem", lineHeight: 1.6, margin: 0 }}>
        {subtitle}
      </p>
    </div>
  );
}
