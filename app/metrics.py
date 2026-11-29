"""The owner's Metrics page: sign-ups, active accounts, retention, Milo questions and plans.

Asked for on 2026-10-23 as "an owner-only metrics page from Optic's own database ... no
third-party analytics". Everything here is counted from tables Optic already keeps, plus
two small ones that migration 18 adds because the existing ones cannot answer the
question:

* **Which days an account used Optic** (`activity_days`). A session row keeps only its
  latest use and is deleted at sign-out, so a week in which someone was active is lost
  as soon as they come back. A row per account per UTC day is written on each page load
  (`/api/auth/me`) and each sign-in. Weekly actives are counted from it, and only for
  weeks it covers.
* **One row per question to Milo** (`milo_questions`). The usage ledger records model
  calls, and one chat question can take several (the tool loop), so calls are not
  questions. A row is written when a question passes the allowance, whoever asks.

Nothing records pages viewed, what was asked, or anything about a visitor beyond the
account id. The owner's own accounts (ADMIN_EMAILS) are left out of every count and
reported as left out, so the owner's testing does not read as customers.

Weeks start on Monday, in UTC, as the stored timestamps are.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from . import ai_store, db
from .auth import admin as auth_admin
from .auth import store as auth_store

log = logging.getLogger("optic.metrics")

WEEKS = 12
RETENTION_DAYS = 28
KINDS = {"chat": "Milo chat", "research": "Deep research", "scan": "Scan requests",
         "portfolio": "Portfolio briefings (Brokerage)",
         # counted since the earnings brief went through the allowance; it showed as its raw id (Phase 10 analytics review)
         "earnings_brief": "Earnings briefs",
         "investigation": "Investigation steps"}

# One definition of a question to Milo, printed above both figures on the owner's page (audit round, Q02).
QUESTION_DEFINITION = ("A question to Milo is one request that passed the allowance, through chat, deep research, an "
                       "earnings brief, a scan request, an investigation step or a portfolio briefing. Your own are "
                       "left out.")


# ------------------------------------------------------------------ recording

def note_active(user_id: Optional[str], now: Optional[datetime] = None) -> None:
    """This account used Optic today. Never raises: a page load is not worth failing over it."""
    if not user_id:
        return
    day = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date().isoformat()
    try:
        db.execute("INSERT OR IGNORE INTO activity_days (user_id, day) VALUES (?, ?)", (user_id, day))
    except Exception as exc:                                     # noqa: BLE001
        log.warning("activity day not recorded: %s", exc)


def note_question(user_id: Optional[str], kind: str) -> None:
    """One question to Milo passed the allowance. Guests are recorded without an id."""
    try:
        db.execute("INSERT INTO milo_questions (at, user_id, kind) VALUES (?, ?, ?)",
                   (db.utcnow(), user_id or None, kind))
    except Exception as exc:                                     # noqa: BLE001
        log.warning("Milo question not recorded: %s", exc)


def paid_user_ids() -> List[str]:
    """Accounts on a paid plan that is in force, read as `auth_store.subscription` reads one (the newest row)."""
    latest: Dict[str, Dict[str, Any]] = {}
    for r in db.rows("SELECT user_id, plan, status FROM subscriptions ORDER BY created_at"):
        latest[r["user_id"]] = r
    return sorted(uid for uid, r in latest.items()
                  if r["plan"] in auth_store.PLANS and r["plan"] != "free" and r["status"] in auth_store.ENTITLED_STATUSES)


def questions_since(since: str) -> Optional[int]:
    """Questions to Milo at or after `since` (the `db.utcnow()` format) from guests and free accounts, or None when
    the table cannot be read. What the server-wide daily ceiling counts (SEC-01, Phase 10): the owner's are left out,
    and so are paying readers', who have their plan's own caps and are not refused by the ceiling (cost audit)."""
    owners = sorted(auth_admin.emails())
    sql = "SELECT COUNT(*) AS n FROM milo_questions q LEFT JOIN users u ON u.id = q.user_id WHERE q.at >= ?"
    params: List[Any] = [since]
    if owners:
        sql += " AND (u.email IS NULL OR lower(u.email) NOT IN ({}))".format(",".join("?" for _ in owners))
        params += owners
    try:
        paid = paid_user_ids()
        if paid:
            sql += " AND (q.user_id IS NULL OR q.user_id NOT IN ({}))".format(",".join("?" for _ in paid))
            params += paid
        return int(db.rows(sql, params)[0]["n"] or 0)
    except Exception as exc:                                     # noqa: BLE001
        log.warning("Milo questions not counted: %s", exc)
        return None


# ------------------------------------------------------------------ reading

def _ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _tracking_since() -> Optional[date]:
    """The day migration 18 was applied: the first day activity and questions were recorded."""
    found = db.row("SELECT applied_at FROM schema_migrations WHERE version = 18")
    at = _ts((found or {}).get("applied_at"))
    return at.date() if at else None


def owner_ids(users: Optional[List[Dict[str, Any]]] = None) -> set:
    """The account ids of the owner's own accounts (ADMIN_EMAILS), verified or not, so the owner's testing does
    not read as customers. One answer for this page and the three signals (app/usage.py), so the two cannot
    disagree about who the owner is."""
    owners = auth_admin.emails()
    if not owners:
        return set()
    if users is None:
        users = db.rows("SELECT id, email FROM users")
    return {u["id"] for u in users if (u["email"] or "").lower() in owners}


def _question_tally(now: datetime, owners: Optional[set] = None, since_all: Optional[str] = None,
                    weeks: Optional[List[str]] = None) -> Dict[str, Any]:
    """Every `milo_questions` row counted once: by kind and in total, for today (UTC), the last 7 days, the last 30 days
    and all rows at or after `since_all` (all rows when None). The owner's rows are left out and counted apart. The
    one place a question is counted, so the Metrics page's table and the usage headline cannot disagree. `weeks` (ISO
    dates of Mondays) adds a per-week count, `by_week`, for the Owner report."""
    if owners is None:
        owners = owner_ids()
    rows = db.rows("SELECT at, user_id, kind FROM milo_questions")
    day_cut = now.replace(hour=0, minute=0, second=0, microsecond=0)
    cuts = {"today": day_cut, "last_7_days": now - timedelta(days=7), "last_30_days": now - timedelta(days=30)}
    since = _ts(since_all) if since_all else None

    def blank(kind: str, label: str) -> Dict[str, Any]:
        return {"kind": kind, "label": label, "today": 0, "last_7_days": 0, "last_30_days": 0, "all": 0}

    by_kind: Dict[str, Dict[str, Any]] = {}
    total = blank("all", "All questions")
    owner_questions, guests_7d, askers_7d = 0, 0, set()
    by_week = {w: 0 for w in (weeks or [])}
    for r in rows:
        at = _ts(r["at"])
        if r["user_id"] in owners:
            owner_questions += 1
            continue
        if at and _monday(at.date()).isoformat() in by_week:
            by_week[_monday(at.date()).isoformat()] += 1
        k = by_kind.setdefault(r["kind"], blank(r["kind"], KINDS.get(r["kind"], r["kind"])))
        for tgt in (k, total):
            if since is None or (at and at >= since):
                tgt["all"] += 1
            for name, cut in cuts.items():
                if at and at >= cut:
                    tgt[name] += 1
        if at and at >= cuts["last_7_days"]:
            if r["user_id"]:
                askers_7d.add(r["user_id"])
            else:
                guests_7d += 1
    ordered = sorted(by_kind.values(), key=lambda k: list(KINDS).index(k["kind"]) if k["kind"] in KINDS else 99)
    return {"by_kind": ordered, "total": total, "owner_questions": owner_questions, "guests_7d": guests_7d,
            "askers_7d": askers_7d, "by_week": by_week}


def question_totals(now: Optional[datetime] = None, since_all: Optional[str] = None) -> Dict[str, int]:
    """Questions to Milo with the owner's left out: {"today", "last_7_days", "last_30_days", "all"} (`all` from
    `since_all` when given). What the usage page's headline row shows; the Metrics table's total row is the same
    number by construction."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    t = _question_tally(now, None, since_all)["total"]
    return {k: t[k] for k in ("today", "last_7_days", "last_30_days", "all")}


def question_weeks(weeks: List[str], now: Optional[datetime] = None) -> Dict[str, int]:
    """Questions to Milo per week (Monday to Sunday, UTC; `weeks` are the Mondays as ISO dates), the owner's left
    out. Counted by `_question_tally`, so the Owner report's weekly row cannot disagree with the Metrics page."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return _question_tally(now, None, None, weeks)["by_week"]


def overview(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today = now.date()
    users = db.rows(
        "SELECT u.id, u.email, u.email_verified, u.is_active, u.created_at, u.last_login_at, "
        "(SELECT MAX(s.last_used_at) FROM sessions s WHERE s.user_id = u.id) AS session_used_at "
        "FROM users u")
    owner_ids_ = owner_ids(users)
    people = [u for u in users if u["id"] not in owner_ids_]
    ids = {u["id"] for u in people}

    days: Dict[str, List[date]] = {}
    for r in db.rows("SELECT user_id, day FROM activity_days"):
        if r["user_id"] in ids:
            days.setdefault(r["user_id"], []).append(date.fromisoformat(r["day"]))
    since = _tracking_since()

    def last_active(u: Dict[str, Any]) -> Optional[datetime]:
        known = [t for t in (_ts(u["last_login_at"]), _ts(u["session_used_at"])) if t]
        known += [datetime(d.year, d.month, d.day, tzinfo=timezone.utc) for d in days.get(u["id"], [])]
        return max(known) if known else None

    seen = {u["id"]: last_active(u) for u in people}
    created = {u["id"]: _ts(u["created_at"]) for u in people}

    # ---- weeks: sign-ups and weekly actives
    this_week = _monday(today)
    weeks = []
    for i in range(WEEKS - 1, -1, -1):
        start = this_week - timedelta(weeks=i)
        end = start + timedelta(days=6)
        joined = [u for u in people if created[u["id"]] and start <= created[u["id"]].date() <= end]
        covered = since is not None and end >= since
        active = (sum(1 for uid, ds in days.items() if any(start <= d <= end for d in ds))
                  if covered else None)
        weeks.append({"week_start": start.isoformat(), "partial": end >= today,
                      "signups": len(joined), "verified": sum(1 for u in joined if u["email_verified"]),
                      "active_accounts": active,
                      "active_from": since.isoformat() if covered and since > start else None})

    def active_within(n: int) -> int:
        cut = now - timedelta(days=n)
        return sum(1 for t in seen.values() if t and t >= cut)

    # ---- 4-week retention by sign-up week
    cohorts = []
    for w in weeks:
        start = date.fromisoformat(w["week_start"])
        members = [uid for uid, c in created.items() if c and start <= c.date() <= start + timedelta(days=6)]
        due = [uid for uid in members if created[uid] + timedelta(days=RETENTION_DAYS) <= now]
        kept = [uid for uid in due if seen[uid] and seen[uid] >= created[uid] + timedelta(days=RETENTION_DAYS)]
        cohorts.append({"week_start": w["week_start"], "signups": len(members), "measurable": len(due),
                        "retained": len(kept),
                        "retained_pct": round(len(kept) / len(due) * 100.0, 1) if due else None})

    # ---- Milo questions, by what was asked through (the same rows and the same function the usage page's headline reads)
    tally = _question_tally(now, owner_ids_)
    questions = tally["by_kind"]
    askers_7d, guests_7d, owner_questions = tally["askers_7d"], tally["guests_7d"], tally["owner_questions"]

    # ---- plans, as the entitlement code reads them
    plans: Dict[str, Dict[str, Any]] = {}
    for u in people:
        sub = auth_store.subscription(u["id"])
        p = plans.setdefault(sub["plan"], {"plan": sub["plan"], "label": sub["label"], "accounts": 0})
        p["accounts"] += 1

    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tracking_since": since.isoformat() if since else None,
        "owners_left_out": len(owner_ids_),
        "accounts": {"total": len(people), "verified": sum(1 for u in people if u["email_verified"]),
                     "deactivated": sum(1 for u in people if not u["is_active"]),
                     "active_7_days": active_within(7), "active_30_days": active_within(30)},
        "weeks": weeks,
        "retention": {"days": RETENTION_DAYS, "cohorts": cohorts},
        "questions": {"definition": QUESTION_DEFINITION, "by_kind": questions, "total": tally["total"],
                      "askers_7_days": len(askers_7d), "guest_questions_7_days": guests_7d,
                      "owner_questions_left_out": owner_questions},
        "model_calls": ai_store.calls_by_feature(now.timestamp()),
        "plans": sorted(plans.values(), key=lambda p: -p["accounts"]),
    }
