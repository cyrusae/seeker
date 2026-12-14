"""Bulk clear-out of the review queue (Review → Clear out).

For "nothing wrong with these postings, I just can't deal with them now":
after a break, or when the queue has grown past what anyone can face.
Rejecting them would teach the scorer that they were bad matches, so cleared
jobs go to statuses the tuning code never reads:

- 'set_aside': a fine posting, just not now. If a source lists it again after
  REPOST_GAP_DAYS without listing it, it comes back to review (resurface()).
- 'stale': jobs in the batch that already look closed or old by the Review
  page's own measure (flagged closed, deadline passed, unseen
  STALE_AFTER_DAYS). This is what the "probably stale" view does to them anyway.

Each clear-out is one row in aside_batches, so a whole batch can be undone.
"""
import json
from datetime import date

from . import db
from .config import settings

# Filter keys read from the Clear-out form. All optional; they AND together.
INT_FILTERS = ("unseen_days", "first_days", "score_below")
DATE_FILTERS = ("unseen_before", "first_before")


def parse_filters(params) -> dict:
    """Pull the clear-out filters from query params (a Starlette QueryParams or
    a plain dict of lists). Junk values are dropped, not errors."""
    get = params.get
    getlist = getattr(params, "getlist", lambda k: params.get(k) or [])
    f: dict = {"applicant": (get("applicant") or "").strip()}
    for k in INT_FILTERS:
        try:
            v = int(get(k) or "")
            if v >= 0:
                f[k] = v
        except ValueError:
            pass
    for k in DATE_FILTERS:
        try:
            f[k] = date.fromisoformat(get(k) or "").isoformat()
        except ValueError:
            pass
    companies = [c for c in getlist("company") if c]
    if companies:
        f["company"] = companies
    ids = [i for i in getlist("ids") if i]
    if ids:
        f["ids"] = ids
    if get("stale_only") == "1":
        f["stale_only"] = True
    return f


def has_criteria(f: dict) -> bool:
    return any(k in f for k in (*INT_FILTERS, *DATE_FILTERS, "company", "ids", "stale_only"))


def describe(f: dict) -> str:
    """Plain-language summary, stored with the batch and shown on the page."""
    parts = []
    if "ids" in f:
        parts.append(f"{len(f['ids'])} picked by hand")
    if "unseen_days" in f:
        parts.append(f"not listed in {f['unseen_days']}+ days")
    if "unseen_before" in f:
        parts.append(f"not listed since {f['unseen_before']}")
    if "first_days" in f:
        parts.append(f"first seen {f['first_days']}+ days ago")
    if "first_before" in f:
        parts.append(f"first seen before {f['first_before']}")
    if "score_below" in f:
        parts.append(f"score below {f['score_below']}")
    if "company" in f:
        parts.append("at " + ", ".join(f["company"]))
    if f.get("stale_only"):
        parts.append("looks closed or old")
    return "; ".join(parts) or "everything"


def _ago(days: int) -> str:
    """SQL expression for 'days ago' in the same ISO shape the rows use."""
    return f"strftime('%Y-%m-%dT%H:%M:%S', 'now', '-{int(days)} days')"


def matching(conn, f: dict, looks_stale) -> list:
    """Review-queue jobs for f['applicant'] that pass every filter, best score
    first. looks_stale(row) is the Review page's own stale test."""
    if not f.get("applicant") or not has_criteria(f):
        return []
    q = ["SELECT * FROM jobs WHERE status='pending_user_review' AND applicant_id=?"]
    args: list = [f["applicant"]]
    seen = "COALESCE(last_seen_at, created_at)"
    if "unseen_days" in f:
        q.append(f"{seen} < {_ago(f['unseen_days'])}")
    if "unseen_before" in f:
        q.append(f"{seen} < ?")
        args.append(f["unseen_before"])
    if "first_days" in f:
        q.append(f"created_at < {_ago(f['first_days'])}")
    if "first_before" in f:
        q.append("created_at < ?")
        args.append(f["first_before"])
    if "score_below" in f:
        q.append("COALESCE(score, 0) < ?")
        args.append(f["score_below"])
    if "company" in f:
        q.append(f"COALESCE(company, '') IN ({','.join('?' * len(f['company']))})")
        args += f["company"]
    if "ids" in f:
        q.append(f"id IN ({','.join('?' * len(f['ids']))})")
        args += f["ids"]
    rows = conn.execute(" AND ".join(q) + " ORDER BY score DESC", args).fetchall()
    if f.get("stale_only"):
        rows = [r for r in rows if looks_stale(r)]
    return rows


def company_counts(conn, applicant: str) -> list:
    """(company, n) in this applicant's review queue, biggest first."""
    return [(r["c"], r["n"]) for r in conn.execute(
        "SELECT COALESCE(company, '') c, COUNT(*) n FROM jobs "
        "WHERE status='pending_user_review' AND applicant_id=? "
        "GROUP BY 1 ORDER BY n DESC, c", (applicant,))]


def apply(conn, applicant: str, job_ids: list[str], description: str,
          looks_stale) -> dict:
    """Clear these jobs out of review as one undoable batch. Only touches jobs
    still in this applicant's review queue (a stale form can't move anything
    else). Returns {"batch": id, "aside": n, "stale": n}."""
    if not job_ids:
        return {"batch": None, "aside": 0, "stale": 0}
    marks = ",".join("?" * len(job_ids))
    rows = conn.execute(
        f"SELECT * FROM jobs WHERE id IN ({marks}) AND applicant_id=? "
        f"AND status='pending_user_review'", [*job_ids, applicant]).fetchall()
    if not rows:
        return {"batch": None, "aside": 0, "stale": 0}
    batch, now = db.new_id(), db.now()
    stale = [r["id"] for r in rows if looks_stale(r)]
    aside = [r["id"] for r in rows if r["id"] not in set(stale)]
    snapshot = {r["id"]: {"closed_at": r["closed_at"], "closed_reason": r["closed_reason"],
                          "closure_dismissed": r["closure_dismissed"]} for r in rows}
    if aside:
        m = ",".join("?" * len(aside))
        conn.execute(f"UPDATE jobs SET status='set_aside', reviewed_at=?, aside_batch=?, "
                     f"resurfaced_at=NULL WHERE id IN ({m})", [now, batch, *aside])
    if stale:
        # same fields as main._set_stale, plus the batch for undo
        m = ",".join("?" * len(stale))
        conn.execute(f"""UPDATE jobs SET status='stale', reviewed_at=?, aside_batch=?,
                         closed_at=COALESCE(closed_at, ?),
                         closed_reason=COALESCE(closed_reason, 'stale'),
                         closure_dismissed=1, resurfaced_at=NULL
                         WHERE id IN ({m})""", [now, batch, now, *stale])
    conn.execute("INSERT INTO aside_batches (id, applicant_id, created_at, description, "
                 "n_aside, n_stale, snapshot) VALUES (?,?,?,?,?,?,?)",
                 (batch, applicant, now, description, len(aside), len(stale),
                  json.dumps(snapshot)))
    return {"batch": batch, "aside": len(aside), "stale": len(stale)}


def recent_batches(conn, applicant: str, limit: int = 10) -> list:
    """Latest batches for this applicant, with how many of their jobs are still
    cleared (some may have resurfaced or been restored one by one since)."""
    return conn.execute(
        """SELECT b.*, (SELECT COUNT(*) FROM jobs j WHERE j.aside_batch=b.id
                        AND j.status IN ('set_aside','stale')) still_out
           FROM aside_batches b WHERE b.applicant_id=?
           ORDER BY b.created_at DESC LIMIT ?""", (applicant, limit)).fetchall()


def undo(conn, batch_id: str) -> int:
    """Put a batch's jobs back in review exactly as they were. Jobs that have
    moved on since (resurfaced, restored, re-decided) are left alone.
    Returns the count restored."""
    b = conn.execute("SELECT * FROM aside_batches WHERE id=?", (batch_id,)).fetchone()
    if b is None or b["undone_at"]:
        return 0
    snap = json.loads(b["snapshot"])
    n = 0
    for r in conn.execute("SELECT id FROM jobs WHERE aside_batch=? AND status IN "
                          "('set_aside','stale')", (batch_id,)).fetchall():
        s = snap.get(r["id"], {})
        conn.execute("UPDATE jobs SET status='pending_user_review', reviewed_at=NULL, "
                     "aside_batch=NULL, closed_at=?, closed_reason=?, closure_dismissed=? "
                     "WHERE id=?", (s.get("closed_at"), s.get("closed_reason"),
                                    s.get("closure_dismissed") or 0, r["id"]))
        n += 1
    conn.execute("UPDATE aside_batches SET undone_at=? WHERE id=?", (db.now(), batch_id))
    return n


def resurface(conn, applicant_id: str, relisted_keys) -> int:
    """Called during ingest, BEFORE last_seen_at is refreshed: set-aside jobs
    that a source lists again after REPOST_GAP_DAYS of silence come back to
    review, marked as relisted. A job that never stopped being listed stays
    set aside: that's the same ad you already cleared, not a new opening."""
    keys = list(relisted_keys)
    if not keys:
        return 0
    now, n = db.now(), 0
    for k in keys:
        n += conn.execute(
            f"UPDATE jobs SET status='pending_user_review', resurfaced_at=?, "
            f"aside_batch=NULL, reviewed_at=NULL WHERE applicant_id=? AND dedupe_key=? "
            f"AND status='set_aside' "
            f"AND COALESCE(last_seen_at, created_at) < {_ago(settings.repost_gap_days)}",
            (now, applicant_id, k)).rowcount
    return n
