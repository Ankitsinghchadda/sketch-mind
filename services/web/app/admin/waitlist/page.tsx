"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "../../auth-context";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

type Status = "pending" | "contacted" | "granted" | "declined";

interface WaitlistRow {
  id: string;
  user_id: string;
  email: string;
  source: "educational_quota" | "path_quota" | "manual";
  note: string | null;
  status: Status;
  created_at: string;
  contacted_at: string | null;
  name?: string | null;
  avatar_url?: string | null;
}

const SOURCE_LABEL: Record<WaitlistRow["source"], string> = {
  educational_quota: "Videos",
  path_quota: "Paths",
  manual: "Manual",
};

const STATUS_COLOR: Record<Status, string> = {
  pending: "#f59e0b",
  contacted: "#38bdf8",
  granted: "#22c55e",
  declined: "#ef4444",
};

const STATUS_FILTERS: ("all" | Status)[] = [
  "all",
  "pending",
  "contacted",
  "granted",
  "declined",
];

export default function AdminWaitlistPage() {
  const router = useRouter();
  const { user, token, loading: authLoading } = useAuth();
  const [rows, setRows] = useState<WaitlistRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [filter, setFilter] = useState<"all" | Status>("all");

  // Admin-only: bounce non-admins back to the marketing landing.
  useEffect(() => {
    if (!authLoading && !user?.is_admin) router.replace("/");
  }, [authLoading, user?.is_admin, router]);

  const fetchRows = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/api/admin/waitlist`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error(`Failed to load (${res.status})`);
      setRows(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load waitlist");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    if (user?.is_admin && token) fetchRows();
  }, [user?.is_admin, token, fetchRows]);

  async function setStatus(id: string, status: Status) {
    if (!token) return;
    setBusy(id);
    try {
      const res = await fetch(
        `${API_URL}/api/admin/waitlist/${id}/status`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ status }),
        },
      );
      if (!res.ok) throw new Error(`Update failed (${res.status})`);
      const updated = await res.json();
      setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...updated } : r)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update entry");
    } finally {
      setBusy(null);
    }
  }

  const filteredRows = useMemo(
    () => (filter === "all" ? rows : rows.filter((r) => r.status === filter)),
    [rows, filter],
  );

  const counts = useMemo(() => {
    const out: Record<Status | "all", number> = {
      all: rows.length,
      pending: 0,
      contacted: 0,
      granted: 0,
      declined: 0,
    };
    for (const r of rows) out[r.status]++;
    return out;
  }, [rows]);

  if (authLoading || !user?.is_admin) {
    return (
      <div
        style={{
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          color: "#888",
          background: "#050510",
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
        background:
          "radial-gradient(ellipse at top, rgba(79,70,229,0.18), transparent 60%), #0a0a0c",
        color: "#e9e9ec",
        padding: "3rem 1.5rem 6rem",
      }}
    >
      <div style={{ maxWidth: 1100, margin: "0 auto" }}>
        <Link
          href="/app"
          style={{ color: "#a5b4fc", textDecoration: "none", fontSize: "0.9rem" }}
        >
          &larr; Back to app
        </Link>

        <h1
          style={{
            fontSize: "2.4rem",
            margin: "0.75rem 0 0.25rem",
            letterSpacing: "-0.02em",
          }}
        >
          Waitlist
        </h1>
        <p style={{ color: "#9ca3af", fontSize: "0.95rem", margin: 0 }}>
          Users who hit a quota and asked for full access. Newest first.
        </p>

        {/* Filter chips */}
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.4rem",
            margin: "1.5rem 0 1.25rem",
          }}
        >
          {STATUS_FILTERS.map((f) => {
            const active = filter === f;
            return (
              <button
                key={f}
                onClick={() => setFilter(f)}
                style={{
                  padding: "0.4rem 0.85rem",
                  borderRadius: 999,
                  border: active
                    ? "1px solid rgba(167,139,250,0.5)"
                    : "1px solid rgba(255,255,255,0.08)",
                  background: active
                    ? "rgba(124,58,237,0.18)"
                    : "rgba(255,255,255,0.03)",
                  color: active ? "#ddd6fe" : "#9ca3af",
                  fontSize: "0.78rem",
                  fontWeight: 600,
                  cursor: "pointer",
                  textTransform: "capitalize",
                }}
              >
                {f} ({counts[f]})
              </button>
            );
          })}
        </div>

        {error && (
          <p
            style={{
              color: "#fca5a5",
              fontSize: "0.85rem",
              background: "rgba(127,29,29,0.18)",
              border: "1px solid rgba(252,165,165,0.25)",
              borderRadius: 8,
              padding: "0.6rem 0.85rem",
            }}
          >
            {error}
          </p>
        )}

        {loading ? (
          <p style={{ color: "#666", marginTop: "2rem" }}>Loading entries...</p>
        ) : filteredRows.length === 0 ? (
          <p
            style={{
              color: "#666",
              marginTop: "2rem",
              padding: "2rem",
              textAlign: "center",
              border: "1px dashed rgba(255,255,255,0.08)",
              borderRadius: 14,
            }}
          >
            No entries{filter === "all" ? "" : ` with status "${filter}"`}.
          </p>
        ) : (
          <div
            style={{
              border: "1px solid rgba(255,255,255,0.06)",
              borderRadius: 14,
              overflow: "hidden",
              background: "rgba(15,15,35,0.5)",
            }}
          >
            <table
              style={{
                width: "100%",
                borderCollapse: "collapse",
                fontSize: "0.85rem",
              }}
            >
              <thead>
                <tr
                  style={{
                    background: "rgba(255,255,255,0.03)",
                    color: "#9ca3af",
                    fontWeight: 600,
                    textAlign: "left",
                  }}
                >
                  <Th>User</Th>
                  <Th>Source</Th>
                  <Th>Status</Th>
                  <Th>Joined</Th>
                  <Th>Note</Th>
                  <Th>Actions</Th>
                </tr>
              </thead>
              <tbody>
                {filteredRows.map((r) => (
                  <tr
                    key={r.id}
                    style={{ borderTop: "1px solid rgba(255,255,255,0.04)" }}
                  >
                    <Td>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.6rem" }}>
                        {r.avatar_url ? (
                          <img
                            src={r.avatar_url}
                            alt=""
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
                            {(r.name || r.email).charAt(0).toUpperCase()}
                          </div>
                        )}
                        <div>
                          <div style={{ color: "#e5e7eb", fontWeight: 600 }}>
                            {r.name || "—"}
                          </div>
                          <div style={{ color: "#9ca3af", fontSize: "0.78rem" }}>
                            {r.email}
                          </div>
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <span
                        style={{
                          display: "inline-block",
                          padding: "0.2rem 0.55rem",
                          borderRadius: 999,
                          background: "rgba(255,255,255,0.05)",
                          fontSize: "0.72rem",
                          color: "#cbd5e1",
                          fontWeight: 600,
                        }}
                      >
                        {SOURCE_LABEL[r.source]}
                      </span>
                    </Td>
                    <Td>
                      <span
                        style={{
                          color: STATUS_COLOR[r.status],
                          textTransform: "capitalize",
                          fontWeight: 600,
                        }}
                      >
                        ● {r.status}
                      </span>
                    </Td>
                    <Td>
                      <span style={{ color: "#9ca3af" }}>
                        {new Date(r.created_at).toLocaleDateString(undefined, {
                          month: "short",
                          day: "numeric",
                          year: "2-digit",
                        })}
                      </span>
                    </Td>
                    <Td>
                      <div
                        style={{
                          maxWidth: 260,
                          color: r.note ? "#cbd5e1" : "#555",
                          fontStyle: r.note ? "normal" : "italic",
                          whiteSpace: "pre-wrap",
                        }}
                        title={r.note || undefined}
                      >
                        {r.note || "—"}
                      </div>
                    </Td>
                    <Td>
                      <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                        <ActionButton
                          disabled={busy === r.id || r.status === "contacted"}
                          onClick={() => setStatus(r.id, "contacted")}
                          color="#38bdf8"
                        >
                          Contacted
                        </ActionButton>
                        <ActionButton
                          disabled={busy === r.id || r.status === "granted"}
                          onClick={() => setStatus(r.id, "granted")}
                          color="#22c55e"
                        >
                          Grant
                        </ActionButton>
                        <ActionButton
                          disabled={busy === r.id || r.status === "declined"}
                          onClick={() => setStatus(r.id, "declined")}
                          color="#ef4444"
                        >
                          Decline
                        </ActionButton>
                      </div>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function Th({ children }: { children: React.ReactNode }) {
  return (
    <th
      style={{
        padding: "0.75rem 1rem",
        fontSize: "0.72rem",
        textTransform: "uppercase",
        letterSpacing: "0.06em",
      }}
    >
      {children}
    </th>
  );
}

function Td({ children }: { children: React.ReactNode }) {
  return (
    <td style={{ padding: "0.85rem 1rem", verticalAlign: "top" }}>{children}</td>
  );
}

function ActionButton({
  children,
  onClick,
  disabled,
  color,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  color: string;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      style={{
        padding: "0.3rem 0.65rem",
        borderRadius: 6,
        border: `1px solid ${color}40`,
        background: disabled ? "rgba(255,255,255,0.02)" : `${color}1a`,
        color: disabled ? "#555" : color,
        fontSize: "0.72rem",
        fontWeight: 600,
        cursor: disabled ? "not-allowed" : "pointer",
        transition: "all 0.15s",
      }}
    >
      {children}
    </button>
  );
}
