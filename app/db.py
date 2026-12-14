"""SQLite storage. One file, WAL mode, no ORM."""
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY,
    applicant_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    applicant_id TEXT NOT NULL,
    source TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    url TEXT,
    title TEXT,
    company TEXT,
    location TEXT,
    salary TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'pending_eval',
    -- pending_extract | pending_eval | filtered | pending_user_review | skipped
    -- | rejected | shortlisted | applied | error
    -- | archived (was shortlisted, then withdrawn by the user)
    -- | stale (dismissed from review as closed or too old; not a tuning signal)
    -- | set_aside (cleared from review in bulk: nothing wrong with it, just not
    --   now; not a tuning signal, comes back if the posting is relisted later)
    score INTEGER,
    pitch TEXT,
    concerns TEXT,
    scam_risk TEXT,
    eval_json TEXT,
    escalated INTEGER DEFAULT 0,
    feedback TEXT,
    notes TEXT,   -- reviewer note, kept with the job for later reference
    similar_to TEXT,  -- id of a near-duplicate listing found at ingest (flag, not drop)
    poll_source TEXT,  -- originating adapter (greenhouse, lever, ...); NULL for manual
    closed_at TEXT,    -- set when the posting vanished from its board (see closure sweep)
    closed_reason TEXT,
    missed_count INTEGER NOT NULL DEFAULT 0,  -- consecutive polls a board-listed job was absent
    closure_dismissed INTEGER NOT NULL DEFAULT 0,  -- human said "still open" — stop auto-flagging
    error TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT,
    UNIQUE(applicant_id, dedupe_key)
);
-- Legacy: in-pipeline document generation was removed (drafting now happens
-- in a chat session outside the app). Table kept only so old rows/files from
-- before the removal aren't orphaned; nothing writes to it anymore.
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    kind TEXT NOT NULL,           -- resume | cover_letter | scaffold
    path_md TEXT NOT NULL,
    path_html TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage_log (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS comparisons (
    id TEXT PRIMARY KEY,
    job_a TEXT NOT NULL,          -- the pair, always stored a<b so lookup is order-free
    job_b TEXT NOT NULL,
    sig TEXT NOT NULL,            -- hash of both descriptions; mismatch => cache is stale
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(job_a, job_b)
);
-- One row per bulk clear-out (Review → Clear out), so a whole batch can be
-- undone. snapshot = {job_id: {closed_at, closed_reason, closure_dismissed}}
-- as they were before, for an exact undo of the jobs that went to 'stale'.
CREATE TABLE IF NOT EXISTS aside_batches (
    id TEXT PRIMARY KEY,
    applicant_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    description TEXT NOT NULL,
    n_aside INTEGER NOT NULL,
    n_stale INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    undone_at TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def get_meta(key: str) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, value))


def connect() -> sqlite3.Connection:
    os.makedirs(settings.data_dir, exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # Default busy timeout is 0: any lock contention raises "database is locked"
    # immediately. WAL keeps readers non-blocking, but two writers still collide;
    # wait up to 10s for the lock to clear instead of crashing the worker.
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def init_db():
    with connect() as conn:
        conn.executescript(SCHEMA)
        # lightweight migrations for columns added after first release
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}
        if "notes" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN notes TEXT")
        if "similar_to" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN similar_to TEXT")
        if "poll_source" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN poll_source TEXT")
            conn.execute("ALTER TABLE jobs ADD COLUMN closed_at TEXT")
            conn.execute("ALTER TABLE jobs ADD COLUMN closed_reason TEXT")
            conn.execute("ALTER TABLE jobs ADD COLUMN missed_count INTEGER NOT NULL DEFAULT 0")
        if "closure_dismissed" not in cols:
            conn.execute("ALTER TABLE jobs ADD COLUMN closure_dismissed INTEGER NOT NULL DEFAULT 0")
        pcols = {r[1] for r in conn.execute("PRAGMA table_info(profiles)")}
        if "note" not in pcols:
            # optional "what I was trying to fix" for a profile version,
            # shown at the top of its gate change report
            conn.execute("ALTER TABLE profiles ADD COLUMN note TEXT")
        if "gate_score" not in cols:
            # Jev gate result (shadow or live): score, the gate_evals request
            # it came from (so a refit can rescore without a model call), and
            # a small JSON summary (vetoes, scam, deadline, reasons).
            conn.execute("ALTER TABLE jobs ADD COLUMN gate_score REAL")
            conn.execute("ALTER TABLE jobs ADD COLUMN gate_req TEXT")
            conn.execute("ALTER TABLE jobs ADD COLUMN gate_json TEXT")
        if "spot_check" not in cols:
            # surfaced at random from below the review floor, to keep the
            # gate's training labels from only covering jobs it already liked
            conn.execute("ALTER TABLE jobs ADD COLUMN spot_check INTEGER NOT NULL DEFAULT 0")
        if "last_seen_at" not in cols:
            # Last time a source listing (or a direct-URL liveness check) showed
            # the posting still up. Existing rows start at first-seen — the
            # most recent sighting we can actually vouch for.
            conn.execute("ALTER TABLE jobs ADD COLUMN last_seen_at TEXT")
            conn.execute("UPDATE jobs SET last_seen_at = created_at")
        if "aside_batch" not in cols:
            # which clear-out batch moved this job out of review (for undo),
            # and when a set-aside job came back because it was relisted
            conn.execute("ALTER TABLE jobs ADD COLUMN aside_batch TEXT")
            conn.execute("ALTER TABLE jobs ADD COLUMN resurfaced_at TEXT")


# --- profiles ---------------------------------------------------------------

def import_profile(profile: dict, note: str | None = None) -> int:
    """Store a new version of an applicant profile. Returns the version.
    `note`: optional "what this version is trying to fix"."""
    applicant_id = profile["applicant_id"]
    with connect() as conn:
        row = conn.execute(
            "SELECT MAX(version) v FROM profiles WHERE applicant_id=?", (applicant_id,)
        ).fetchone()
        version = (row["v"] or 0) + 1
        conn.execute(
            "INSERT INTO profiles (id, applicant_id, version, json, created_at, note) "
            "VALUES (?,?,?,?,?,?)",
            (new_id(), applicant_id, version, json.dumps(profile, sort_keys=True), now(),
             (note or "").strip() or None),
        )
    return version


def latest_profile(conn, applicant_id: str) -> dict | None:
    row = conn.execute(
        "SELECT json FROM profiles WHERE applicant_id=? ORDER BY version DESC LIMIT 1",
        (applicant_id,),
    ).fetchone()
    return json.loads(row["json"]) if row else None


def all_applicants(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT applicant_id, MAX(version) FROM profiles GROUP BY applicant_id"
    ).fetchall()
    return [latest_profile(conn, r["applicant_id"]) for r in rows]


# --- jobs -------------------------------------------------------------------

def insert_job(conn, **f) -> str | None:
    """Insert a job; returns id, or None if it's a duplicate for that applicant.
    Pass `id` to pre-assign one (ingest plans its inserts before writing)."""
    jid = f.get("id") or new_id()
    try:
        conn.execute(
            """INSERT INTO jobs (id, applicant_id, source, dedupe_key, url, title,
                 company, location, salary, description, status, similar_to,
                 poll_source, error, created_at, last_seen_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                jid, f["applicant_id"], f["source"], f["dedupe_key"],
                f.get("url"), f.get("title"), f.get("company"), f.get("location"),
                f.get("salary"), f.get("description"),
                f.get("status", "pending_eval"), f.get("similar_to"),
                # _source is the adapter name tagged on by fetch_for_profile
                f.get("_source"), f.get("error"), now(), now(),
            ),
        )
        return jid
    except sqlite3.IntegrityError:
        return None


def touch_seen(conn, applicant_id: str, keys) -> None:
    """Stamp last_seen_at=now on stored jobs whose dedupe key a source just
    listed again — evidence the posting is still being advertised."""
    ts = now()
    conn.executemany(
        "UPDATE jobs SET last_seen_at=? WHERE applicant_id=? AND dedupe_key=?",
        [(ts, applicant_id, k) for k in keys])


def monthly_spend(conn) -> float:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    row = conn.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) c FROM usage_log WHERE ts LIKE ?",
        (month + "%",),
    ).fetchone()
    return row["c"]


def log_usage(role: str, provider: str, model: str, in_tok: int, out_tok: int, cost: float):
    with connect() as conn:
        conn.execute(
            "INSERT INTO usage_log (id, ts, role, provider, model, input_tokens, output_tokens, cost_usd)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (new_id(), now(), role, provider, model, in_tok, out_tok, cost),
        )
