"use client";
import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth-context";

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (config: Record<string, unknown>) => void;
          renderButton: (element: HTMLElement, config: Record<string, unknown>) => void;
        };
      };
    };
  }
}

export default function LoginPage() {
  const { loginWithGoogle, googleClientId, user } = useAuth();
  const buttonRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Redirect if already logged in
  useEffect(() => {
    if (user) window.location.href = "/app";
  }, [user]);

  useEffect(() => {
    if (!googleClientId) return;

    // Load the Google Identity Services script
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.onload = () => {
      window.google?.accounts.id.initialize({
        client_id: googleClientId,
        callback: handleGoogleResponse,
      });
      if (buttonRef.current) {
        window.google?.accounts.id.renderButton(buttonRef.current, {
          theme: "filled_black",
          size: "large",
          shape: "pill",
          width: 360,
          text: "signin_with",
        });
      }
    };
    document.head.appendChild(script);
    return () => {
      document.head.removeChild(script);
    };
  }, [googleClientId]);

  async function handleGoogleResponse(response: { credential: string }) {
    setError(null);
    setLoading(true);
    try {
      await loginWithGoogle(response.credential);
      window.location.href = "/app";
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        background: "#050510",
        padding: "1rem",
        position: "relative",
        overflow: "hidden",
      }}
    >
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
            "radial-gradient(ellipse 60% 60% at 50% 50%, #000 30%, transparent 90%)",
          WebkitMaskImage:
            "radial-gradient(ellipse 60% 60% at 50% 50%, #000 30%, transparent 90%)",
          pointerEvents: "none",
        }}
      />
      {/* Decorative background orbs */}
      <div
        aria-hidden
        style={{
          position: "fixed",
          top: "10%",
          left: "15%",
          width: 300,
          height: 300,
          borderRadius: "50%",
          background: "radial-gradient(circle, rgba(124,58,237,0.18) 0%, transparent 70%)",
          filter: "blur(60px)",
          pointerEvents: "none",
          animation: "login-drift-a 20s ease-in-out infinite",
        }}
      />
      <div
        aria-hidden
        style={{
          position: "fixed",
          bottom: "15%",
          right: "10%",
          width: 400,
          height: 400,
          borderRadius: "50%",
          background: "radial-gradient(circle, rgba(168,85,247,0.14) 0%, transparent 70%)",
          filter: "blur(80px)",
          pointerEvents: "none",
          animation: "login-drift-b 24s ease-in-out infinite",
        }}
      />

      {/* Aurora glow behind the card */}
      <div
        aria-hidden
        className="login-aurora"
        style={{
          position: "absolute",
          width: 480,
          height: 480,
          borderRadius: "50%",
          background:
            "radial-gradient(ellipse at 20% 50%, rgba(244,114,182,0.30), transparent 60%), radial-gradient(ellipse at 80% 50%, rgba(124,58,237,0.45), transparent 60%)",
          filter: "blur(50px)",
          pointerEvents: "none",
          zIndex: 0,
        }}
      />

      <div
        style={{
          position: "relative",
          zIndex: 1,
          width: "100%",
          maxWidth: 420,
          background: "rgba(10,10,28,0.78)",
          backdropFilter: "blur(20px) saturate(140%)",
          WebkitBackdropFilter: "blur(20px) saturate(140%)",
          borderRadius: 20,
          border: "1px solid rgba(167,139,250,0.25)",
          padding: "2.5rem 2rem",
          boxShadow: "0 30px 80px rgba(79,70,229,0.18), 0 25px 60px rgba(0,0,0,0.5)",
        }}
      >
        {/* Logo */}
        <div style={{ textAlign: "center", marginBottom: "2rem" }}>
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "0.5rem",
              marginBottom: "0.75rem",
            }}
          >
            <div
              style={{
                width: 44,
                height: 44,
                borderRadius: 14,
                background: "linear-gradient(135deg, #4f46e5, #a855f7)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontSize: "1.4rem",
                fontWeight: 700,
              }}
            >
              S
            </div>
            <span style={{ fontSize: "1.6rem", fontWeight: 700, letterSpacing: "-0.02em" }}>
              SketchMind
            </span>
          </div>
          <p style={{ color: "#888", fontSize: "0.95rem", margin: 0, lineHeight: 1.5 }}>
            Sign in to save your search history
            <br />
            and revisit past videos.
          </p>
        </div>

        {/* Divider */}
        <div
          style={{
            height: 1,
            background: "rgba(255,255,255,0.06)",
            margin: "1.5rem 0",
          }}
        />

        {/* Google Sign-In button */}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: "1rem",
          }}
        >
          {loading && (
            <p style={{ color: "#a5b4fc", fontSize: "0.85rem", margin: 0 }}>
              Signing you in...
            </p>
          )}

          {/* Google renders its button here */}
          <div ref={buttonRef} />

          {!googleClientId && (
            <p style={{ color: "#f59e0b", fontSize: "0.8rem", textAlign: "center", margin: 0 }}>
              Google Client ID not configured.
              <br />
              Set NEXT_PUBLIC_GOOGLE_CLIENT_ID in your environment.
            </p>
          )}
        </div>

        {error && (
          <p
            style={{
              color: "#f87171",
              fontSize: "0.85rem",
              background: "rgba(248,113,113,0.1)",
              borderRadius: 8,
              padding: "0.5rem 0.75rem",
              marginTop: "1rem",
              textAlign: "center",
            }}
          >
            {error}
          </p>
        )}

        {/* Back link */}
        <div style={{ textAlign: "center", marginTop: "1.5rem" }}>
          <a
            href="/"
            style={{
              color: "#a5b4fc",
              fontSize: "0.85rem",
              textDecoration: "none",
            }}
          >
            ← Back to home
          </a>
        </div>
      </div>

      <style>{`
        @keyframes login-drift-a {
          0%, 100% { transform: translate(0, 0) scale(1); }
          50%      { transform: translate(20px, 30px) scale(1.06); }
        }
        @keyframes login-drift-b {
          0%, 100% { transform: translate(0, 0) scale(1); }
          50%      { transform: translate(-25px, -18px) scale(1.05); }
        }
        @keyframes login-aurora-spin {
          0%   { transform: rotate(0deg) scale(1); }
          50%  { transform: rotate(180deg) scale(1.08); }
          100% { transform: rotate(360deg) scale(1); }
        }
        .login-aurora {
          animation: login-aurora-spin 16s linear infinite;
          transform-origin: 50% 50%;
        }
      `}</style>
    </div>
  );
}
