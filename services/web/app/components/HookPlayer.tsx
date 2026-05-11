"use client";
import { forwardRef, useImperativeHandle, useRef } from "react";

type HookStage =
  | "starting"
  | "scripting"
  | "coding"
  | "narrating"
  | "rendering"
  | "fixing"
  | "completed"
  | "failed"
  | "skipped"
  | string
  | null
  | undefined;

export type HookPlayerHandle = {
  /** Trigger native play() — useful for upstream auto-advance triggers. */
  play: () => Promise<void>;
};

type Props = {
  hookVideoUrl?: string | null;
  hookStage?: HookStage;
  hookMessage?: string | null;
  /** Vertical 9:16 layout for shorts. Defaults to 16:9. */
  vertical?: boolean;
  /** Fired when the hook video finishes — host should auto-advance to the
   *  first content video. */
  onEnded?: () => void;
};

const TERMINAL_STAGES = new Set(["completed", "failed", "skipped"]);

const HookPlayer = forwardRef<HookPlayerHandle, Props>(function HookPlayer(
  { hookVideoUrl, hookStage, hookMessage, vertical, onEnded },
  ref,
) {
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useImperativeHandle(ref, () => ({
    play: async () => {
      const v = videoRef.current;
      if (!v) return;
      try {
        await v.play();
      } catch {
        // Autoplay can be blocked; ignore — user can press play manually.
      }
    },
  }));

  // Three render states:
  //   1. Hook ready    → show video player + "▶ Hook" badge
  //   2. In flight     → show progress strip
  //   3. Failed/skipped → render nothing (silent fallback)

  if (hookStage === "failed" || hookStage === "skipped") {
    return null;
  }

  if (hookVideoUrl) {
    return (
      <div
        style={{
          maxWidth: vertical ? 360 : 920,
          margin: "0 auto 1.25rem",
          background: "rgba(15,23,42,0.65)",
          border: "1px solid rgba(251,191,36,0.35)",
          borderRadius: 14,
          padding: "0.85rem",
          boxShadow: "0 10px 40px -12px rgba(251,191,36,0.18)",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.55rem",
            marginBottom: "0.6rem",
          }}
        >
          <span
            style={{
              fontSize: "0.7rem",
              fontWeight: 700,
              letterSpacing: "0.08em",
              padding: "0.2rem 0.55rem",
              borderRadius: 999,
              background: "rgba(251,191,36,0.18)",
              color: "#fde68a",
              textTransform: "uppercase",
            }}
          >
            ▶ Hook
          </span>
          <span style={{ fontSize: "0.78rem", color: "#cbd5f5" }}>
            Plays first — auto-advances to your video
          </span>
        </div>
        <video
          ref={videoRef}
          src={hookVideoUrl}
          controls
          autoPlay
          playsInline
          onEnded={onEnded}
          style={{
            width: "100%",
            aspectRatio: vertical ? "9 / 16" : "16 / 9",
            background: "#000",
            borderRadius: 10,
            display: "block",
          }}
        />
      </div>
    );
  }

  if (hookStage && !TERMINAL_STAGES.has(hookStage)) {
    return (
      <div
        style={{
          maxWidth: vertical ? 360 : 920,
          margin: "0 auto 1.25rem",
          background: "rgba(15,23,42,0.45)",
          border: "1px dashed rgba(251,191,36,0.35)",
          borderRadius: 12,
          padding: "0.7rem 0.9rem",
          display: "flex",
          alignItems: "center",
          gap: "0.65rem",
          fontSize: "0.82rem",
          color: "#fde68a",
        }}
      >
        <span
          aria-hidden
          style={{
            width: 10,
            height: 10,
            borderRadius: "50%",
            background: "#fbbf24",
            boxShadow: "0 0 12px #fbbf24",
            animation: "hookPulse 1.4s ease-in-out infinite",
          }}
        />
        <span style={{ fontWeight: 600 }}>
          {hookMessage || "Crafting your YouTube hook…"}
        </span>
        <style>{`
          @keyframes hookPulse {
            0%, 100% { opacity: 0.4; transform: scale(0.85); }
            50%       { opacity: 1;   transform: scale(1.1); }
          }
        `}</style>
      </div>
    );
  }

  return null;
});

export default HookPlayer;
