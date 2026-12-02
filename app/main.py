"""FastAPI backend for Optic Terminal."""

from __future__ import annotations

import asyncio
import copy
import bisect
import contextvars
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import secrets
import sqlite3
import math
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from . import public_errors
from . import health_extra, investor_routes, chart_routes, milo_routes
from . import legal_text
from . import (ai, brief as brief_mod, feeds as feeds_mod, legal,
               news as news_mod, paper, session as session_mod)
from . import figures as figures_mod
from . import account as account_mod
from . import delays as delays_mod
from . import library as library_mod
from . import indicator_registry as indicator_registry_mod
from .valuation import service as valuation_service
from .valuation import store as valuation_store
from . import billing as billing_mod
from .brokerage import routes as brokerage_routes
from .brokerage import service as brokerage_service
from .brokerage import store as brokerage_store
from .brokerage import workspace as brokerage_workspace
from .brokerage import workspace_routes as brokerage_ws_routes
from . import db as accounts_db
from . import frontend
from . import metrics as metrics_mod
from . import usage as usage_mod
from .auth import admin as auth_admin
from .auth import config as auth_config
from .auth import deps as auth_deps
from .auth import store as auth_store
from .auth import ratelimit as auth_ratelimit
from . import feedback as feedback_mod
from . import ai_store
from .auth import routes as auth_routes
from .auth import store as auth_store
from .runtime import is_hosted
from . import snapshots
from . import universe as universe_mod
from . import symbol_check as symbol_check_mod
from . import earnings_week as earnings_week_mod
from . import research_book as research_book_mod
from . import priority as priority_mod
from . import weekly as weekly_mod
from . import weekly_store
from . import catalysts as catalysts_mod
from . import catalyst_rules as catalyst_rules_mod
from . import catalyst_live as catalyst_live_mod
from . import live_mirror
from .analytics import business as business_mod
from . import digest as digest_mod
from .analytics import cases as cases_mod
from .analytics import congress as congress_mod
from . import papertrade as papertrade_mod
from . import contracts as contracts_mod
from .analytics import screen as screen_mod
from .analytics import stage as stage_mod
from .analytics import screener as screener_mod
from .analytics import scan_request as scan_request_mod
from .analytics import sec_frames as sec_frames_mod
from .analytics import screen_log as screen_log_mod
from .analytics import segments as segments_mod
from .providers import overnight as overnight_mod
from . import insiders as insiders_mod
from . import analysts as analysts_mod
from . import timeline as timeline_mod
from . import investigation as investigation_mod
from .analytics import regime as regime_mod
from .analytics import relperf as relperf_mod
from .analytics import compare as compare_mod
from .analytics import correlation as correlation_mod
from .analytics import global_markets as global_mod
from .analytics import indicators as indicators_mod
from .analytics import wavetrend as wavetrend_mod
from .analytics import patterns as patterns_mod
from .analytics import fair_value as fair_value_mod
from .analytics import pe_history as pe_history_mod
from .analytics import valuation_inputs as valuation_inputs_mod
from .analytics import pattern_stats as pattern_stats_mod
from .analytics import portfolio_risk as portfolio_risk_mod
from .analytics import scenarios as scenarios_mod
from .analytics import evaluate as evaluate_mod
from .analytics import backtest as backtest_mod
from .analytics import stops as stops_mod
from .analytics import pairs as pairs_mod
from .analytics import expiries as expiries_mod
from .analytics import scanners as scanners_mod
from .analytics import series_stats as series_stats_mod
from .analytics import morning_desk as morning_desk_mod
from .analytics import forex as forex_mod
from . import alerts as alerts_mod
from .analytics import econ as econ_mod
from .analytics import pulse as pulse_mod
from .analytics import watchlist as watchlist_mod
from .analytics import setups as setups_mod
from . import knowledge as knowledge_mod
from . import horizon as horizon_mod
from . import rates as rates_mod
from . import iv_history as iv_history_mod
from . import dolthub_vol as dolthub_vol_mod
from .analytics import dispersion as dispersion_mod
from .analytics import straddle_calibration as straddle_cal_mod
from .analytics import iv_cheapness as iv_cheap_mod
from .analytics import vol_surface as vol_surface_mod
from .analytics import liquidity as liquidity_mod
# Option-contract research. Named apart from `contracts_mod` (federal awards,
# imported above): sharing that name shadowed it, and /api/contracts answered
# 500 on every call from 2026-10-13 (32a8f6b) until 2026-10-16.
from .analytics import contracts as option_contracts_mod
from .analytics import contract_picker as contract_picker_mod
from . import shortlist as shortlist_mod
from .analytics import position as position_mod
from . import watch_runner
from . import signal_history
from . import signal_archive
from .desk import edition as desk_edition_mod
from .desk import research as desk_research_mod
from .research import forecasts as research_forecasts
from .research import milo as research_milo
from .research import modes as research_modes
from .research import policy as research_policy
from .research import service as research_service
from . import briefing as briefing_mod
from .analytics import watches as watches_mod
from . import events as events_mod
from .analytics import extras as extras_mod
from .analytics import rotation as rotation_mod
from .analytics import stockmaps as stockmaps_mod
from .analytics import trendlines as trendlines_mod
from .analytics import take_chart as take_chart_mod
from . import milo_tools
from . import milo_data
from .analytics import seasonality as seasonality_mod
from .analytics import sector_board as sector_board_mod
from .analytics import sector_confirm as sector_confirm_mod
from .analytics import sentiment as sentiment_mod
from .analytics import defence as defence_mod
from .analytics import filings as filings_mod
from .analytics import earnings as earnings_mod
from .analytics import entry as entry_mod
from .analytics import flow as flow_mod
from .analytics import fundamentals as fundamentals_mod
from .analytics import gex as gex_mod
from .analytics import greeks_panel, longterm, macro as macro_mod
from .analytics import retirement as retirement_mod
from .analytics import sectors as sectors_mod
from .analytics import structure as structure_mod
from .analytics import swing, technicals
from .providers.tradier import TradierProvider
from .providers import yf as yf_provider_mod
from .providers.yf import PROVIDER as YF_PROVIDER

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from a .env file next to this project, without
    adding a python-dotenv dependency. Existing env vars always win, so a
    real `export` in the shell still overrides the file."""
    env_path = STATIC_DIR.parent / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

# --------------------------------------------------------------- app logging
#
# Without this, nothing this application logs is ever seen.
#
# `logging.basicConfig` exists in exactly one place in the tree, inside
# `app/db.py`'s `if __name__ == "__main__"` block, which uvicorn never reaches.
# Uvicorn configures its own three loggers and leaves the root alone, so every
# `log.info` in this package propagated to a root logger with no handler at the
# default WARNING and was dropped on the floor.
#
# What that cost, and it is not hypothetical. `app/auth/mailer.py` falls back to
# writing a verification link to the log when no relay is configured, and says
# so to the reader: "Email is not configured on this deployment, so the link
# went to the server log." DEPLOY.md and CLAUDE.md repeat the promise. The line
# was never emitted, so on a deployment with no SMTP an address could not be
# confirmed by any route at all -- which also meant `ADMIN_EMAILS` could never
# take effect, because `is_admin` requires a *verified* address. Measured on a
# local server with `--log-level info`: registering an account produced zero
# `[mail:log]` lines.
#
# Two trees, not one, and the first attempt at this fix configured the wrong
# one. Modules here take a logger three ways: `getLogger(__name__)` gives
# `app.*`, `getLogger("uvicorn.error")` borrows uvicorn's (already configured,
# which is why warm-up lines have always been visible and hid the problem), and
# ten call sites use an explicit `optic` or `optic.<area>`. `app/auth/mailer.py`
# is one of those ten -- its logger is `optic.mail` -- so scoping this to the
# package tree alone left the exact line this was written to rescue still
# invisible.
#
# Scoped to our own trees rather than the root, so a dependency's INFO chatter
# does not arrive with it. `propagate = False` because uvicorn's handler is on
# its own loggers rather than root, and leaving propagation on would print each
# line twice the moment anything attaches one there.
for _name in (__package__ or "app", "optic"):
    _pkg_log = logging.getLogger(_name)
    if not _pkg_log.handlers:
        _handler = logging.StreamHandler()
        _handler.setFormatter(
            logging.Formatter("%(levelname)s:     %(name)s - %(message)s"))
        _pkg_log.addHandler(_handler)
        _pkg_log.setLevel(logging.INFO)
        _pkg_log.propagate = False


# One-time tokens travel in query strings (the emailed verify and reset links, the OAuth and brokerage callbacks), and
# uvicorn's access log prints the whole request target: a reset link stays usable for 15 minutes to anyone who can
# read the platform's logs (SEC-02, Phase 10). The values go; the path and the parameter names stay for debugging.
# Search text goes the same way.
# `q` too: what a reader types into search is theirs, not the log's (Phase 10 analytics review)
_SECRET_QUERY = re.compile(r"([?&](?:token|code|state|id_token|access_token|secret|q)=)[^&\s]*", re.I)


class _RedactQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "=" in args[2]:
            record.args = args[:2] + (_SECRET_QUERY.sub(r"\1[redacted]", args[2]),) + args[3:]
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactQuery())


# The interactive API docs and the schema list every route, the owner's and admin ones included: kept for a local
# machine, off on a hosting platform unless OPTIC_API_DOCS=1 asks for them (BUG-006, Phase 10)
_API_DOCS = (not is_hosted()) or os.environ.get("OPTIC_API_DOCS") == "1"
app = FastAPI(title="Optic Terminal", version="1.0.0",
              docs_url="/docs" if _API_DOCS else None, redoc_url="/redoc" if _API_DOCS else None,
              openapi_url="/openapi.json" if _API_DOCS else None)

# ------------------------------------------------------------------ transfer
#
# Compress what goes over the wire. app.js is 1.2 MB of source and styles.css is
# 408 KB, and `StaticFiles` sends both raw: measured, a local request for app.js
# with `Accept-Encoding: gzip` came back 1,258,176 bytes with no
# `Content-Encoding` header at all.
#
# Railway's edge already gzips in production, where the same three files arrive
# as 389 KB, 38 KB and 103 KB. So this is not what makes the live site fast; it
# is here for the two cases the edge does not cover. Local development was
# serving 1.75 MB uncompressed, which is not the shape of the thing being
# tested, and an edge that stops compressing should degrade the transfer rather
# than silently quadruple it.
#
# 800 bytes rather than the 500-byte default: below about that, the gzip header
# and the loss of the proxy's ability to stream cost more than the saving, and
# every JSON payload worth compressing here is far larger.
class _BodyLimit:
    """A request body over the limit is refused with 413 before any handler buffers it (SEC-03, Phase 10).

    Nothing capped a body: one multi-hundred-megabyte POST to any route, signed in or not, would sit in the only
    worker's memory, which DEPLOY.md records being killed near 700 MB. A declared length is checked at once; a
    chunked body with no length is read here up to the limit and handed on. The chat and research routes take
    attachments (four files of 5 MB, base64), so they get room for those."""

    def __init__(self, app: Any) -> None:
        self.app = app

    @staticmethod
    def limit(path: str) -> int:
        if path in ("/api/chat", "/api/research"):
            return ai.ATTACH_MAX_FILES * ai.ATTACH_MAX_BYTES * 4 // 3 + BODY_MAX_BYTES
        return BODY_MAX_BYTES

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        limit = self.limit(scope.get("path") or "")
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True
            if too_big:
                await self._refuse(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        if b"chunked" not in headers.get(b"transfer-encoding", b"").lower():
            await self.app(scope, receive, send)
            return
        chunks: List[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            size += len(message.get("body", b""))
            if size > limit:
                await self._refuse(scope, receive, send)
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        body = b"".join(chunks)
        sent = False

        async def replay() -> Dict[str, Any]:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def _refuse(scope: Dict[str, Any], receive: Any, send: Any) -> None:
        await JSONResponse(status_code=413, content={"detail": "That request is larger than this server accepts."},
                           headers={"Connection": "close"})(scope, receive, send)


BODY_MAX_BYTES = int(os.environ.get("BODY_MAX_BYTES", str(2 * 1024 * 1024)))
# Innermost of the middleware, so the security headers still go on a refusal
app.add_middleware(_BodyLimit)
app.add_middleware(GZipMiddleware, minimum_size=800)

# ------------------------------------------------------ open, with accounts
#
# Every research endpoint still answers anybody. There is no wall in front of the
# terminal: load a ticker, read the analysis, open a chart, run a screen, all
# without an account. That was a deliberate decision and it has not changed.
#
# What accounts add is *keeping* things — a watchlist, saved research,
# preferences — which needs somewhere to put them and someone to own them. See
# `app/auth/` and `app/db.py`. A guest loses nothing they had before.
#
# The one thing that is metered is the assistant: /api/chat and /api/research
# spend real money per call. Guests get a small daily allowance, signing in
# raises it to the account's plan, and a per-IP hourly cap sits over both as the
# burst limit. See _spend_guard.
@app.get("/healthz")
async def healthz() -> Dict[str, bool]:
    """Liveness probe for hosting platforms. Deliberately says nothing else."""
    return {"ok": True}


@app.on_event("startup")
async def _warn_if_open_and_paid() -> None:
    if ai.available().get("enabled"):
        logging.getLogger("uvicorn.error").warning(
            "Pulse is enabled and this server has no access control. Anyone who "
            "can reach the URL can spend Anthropic credits via /api/chat and "
            "/api/research. Unset ANTHROPIC_API_KEY, or put the server behind "
            "access control, if that isn't intended."
        )


# Zero risk-free rate: for 3-8 week swing options the rate contribution to the
# greeks is smaller than the bid/ask spread, and hard-coding a stale rate would
# be worse than being explicit about the simplification.
RISK_FREE = float(os.environ.get("RISK_FREE_RATE", "0.0"))


def _rate() -> float:
    """The rate every option price here uses: the setting, else the 13-week
    bill yield, else 0 (app/rates.py). RISK_FREE stays for callers that read
    the bare setting; it was the 0% every greek used until 2026-10-13."""
    return rates_mod.risk_free(YF_PROVIDER)["rate"]

# PROVIDER serves the "currently loaded ticker" — quote, chain, expirations,
# history — the calls that actually benefit from being real-time. It becomes
# Tradier automatically when TRADIER_ACCESS_TOKEN is set, falling back to
# yfinance's own instance otherwise (so the app works unchanged with no
# credentials configured). YF_PROVIDER is used explicitly, everywhere, for the
# macro/sector symbol universe (FX pairs, futures, index tickers Tradier can't
# serve) and for company fundamentals/news, which Tradier's API doesn't cover
# at all — freshness doesn't matter for those, and switching PROVIDER should
# never silently break them.
_tradier_token = os.environ.get("TRADIER_ACCESS_TOKEN")
if _tradier_token:
    PROVIDER = TradierProvider(
        token=_tradier_token,
        sandbox=os.environ.get("TRADIER_SANDBOX", "false").strip().lower() == "true",
        fallback=YF_PROVIDER,
    )
else:
    PROVIDER = YF_PROVIDER

# The symbol check asks the quote source about a symbol the exchange directory does not list (app/symbol_check.py):
# read when called, so a test's stub provider is the one asked
symbol_check_mod.QUOTE = lambda sym: PROVIDER.quote(sym)
# A saved item's ticker the exchange directory does not list is asked of the quote source (app/library.py listed)
library_mod.QUOTE = lambda sym: PROVIDER.quote(sym)


# Set by the scheduled loops, so everything they run takes the jobs' lane at
# the rate limiter and a reader's fetches go first (see yf.background). A
# context variable because each loop is its own task: set inside one, it is
# seen by that task's _run calls and by nobody else's.
_BACKGROUND_JOB = contextvars.ContextVar("optic_background_job", default=False)


# The daily periods Yahoo answers. A caller's `period` or `range` became part of a cache key as sent, so any string
# made a new entry (S01, Phase 10); anything else is refused here, as Yahoo would have refused it.
_DAILY_PERIODS = frozenset({"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max"})


# Two pools, sized here and not by the machine (round three D2, 2026-11-25). The loop's default executor is
# min(32, CPUs + 4) threads: six on a two-CPU runner or a small Railway machine. On CI one job-lane batch download
# held the provider lock for about 26 s, the readers' legs queued on it filled all six threads, and every route that
# runs through _run waited, so a browser's six connections to the host were all held by them and even the routes
# that need no thread (/api/milo/stance, /api/personas) could not be reached. A thread dump during the reproduction
# (two CPUs, a slow batch) showed the loop itself never blocked for a second; the threads were all waiting on locks.
# So the jobs' lane runs in a bounded pool of its own and can never take a reader's thread, and the readers' pool
# is installed at startup at a size that does not depend on the machine.
READER_THREADS = 32
JOB_THREADS = 8
_READER_POOL = ThreadPoolExecutor(max_workers=READER_THREADS, thread_name_prefix="reader")
_JOB_POOL = ThreadPoolExecutor(max_workers=JOB_THREADS, thread_name_prefix="job")


def _install_reader_pool() -> None:
    """The readers' pool as the loop's default executor, whatever the machine's CPU count (see READER_THREADS);
    asyncio.to_thread uses it too. Called first thing at startup."""
    asyncio.get_running_loop().set_default_executor(_READER_POOL)


def _run(fn, *args, **kwargs):
    """Push blocking provider/analytics work off the event loop: a scheduled job's into the jobs' pool, a reader's
    into the readers' pool (the loop's default executor, set at startup)."""
    if _BACKGROUND_JOB.get():
        def call():
            with yf_provider_mod.background():
                return fn(*args, **kwargs)
        return asyncio.get_running_loop().run_in_executor(_JOB_POOL, call)
    def call():
        return fn(*args, **kwargs)
    return asyncio.get_running_loop().run_in_executor(None, call)


# ------------------------------------------------------------------ assembly


# The ticker build's slow, independent fetches, run side by side on request.
#
# Measured on a cold symbol (PINS, 2026-09-28): macro 2.6s, fundamentals 2.4s,
# SEC filings 0.9s, the sector check 0.7s, and about half a second each for the
# quote, the history, the option chains and the news, 9.3s in all, one after
# another, though nothing waits on another's answer except fundamentals on the
# quote. On the live site first loads measured 9.4s, 10.3s and 58.1s: long
# enough that a reader who pressed Load once took it for broken and pressed it
# again, and the second press found the caches the first had filled. Reported
# as "I need to change the ticker with two inputs, not one".
#
# One pool for the process, not one per request, so an early exit (the 404 for
# a symbol with no prices) leaves nothing to shut down: a leg nobody collects
# finishes and fills its cache. Legs never wait on legs, so the pool cannot
# deadlock against itself, and every provider call is still paced by the
# provider's own limiter.
#
# Thirty-two since the company fetches became legs of their own: a first load
# is now eighteen, and two readers loading at once would otherwise queue each
# other's. A leg can wait on another only through a provider key lock, which
# is held by a thread that is already running, so a full pool still cannot
# deadlock.
_LEG_POOL = ThreadPoolExecutor(max_workers=32, thread_name_prefix="ticker-leg")


class _Timings:
    """Where one request's time went, sent as its Server-Timing header.

    That header because the browser's network panel draws it beside the
    request and `curl -D -` prints it, so reading the live site's numbers needs
    no log access. Every row is milliseconds:

      queue    waiting for a worker thread before the build started
      build    the build, start to finish
      compute  the build's own work, which is `build` less the time it sat
               waiting on a leg
      cpu      CPU the whole process used over the build. Near `build`, the
               server was busy computing rather than waiting on Yahoo; other
               requests running at the same moment count as well.
      <leg>    each fetch, with when it started, how long the rate limiter
               held it, how long it waited on a lock (the same data already
               being fetched by another leg, or the download lock), how long
               its requests took, and how many it made. A wait on the download
               lock is inside a request, so it counts in both.
    """

    def __init__(self) -> None:
        self.t0 = time.perf_counter()
        self.started: Optional[float] = None
        self.ended: Optional[float] = None
        self._cpu: List[float] = []
        self.blocked = 0.0
        self.legs: List[tuple] = []
        self._lock = threading.Lock()

    def begin(self) -> None:
        self.started = time.perf_counter()
        self._cpu = [time.process_time()]

    def finish(self) -> None:
        self.ended = time.perf_counter()
        if self._cpu:
            self._cpu.append(time.process_time())

    def wrap(self, name: str, fn):
        def timed(*args, **kwargs):
            yf_provider_mod.meter_reset()
            began = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                took = time.perf_counter() - began
                gated, locked, fetching, requests = yf_provider_mod.meter_read()
                with self._lock:
                    self.legs.append((name, began - self.t0, took, gated, locked,
                                      fetching, requests))
        return timed

    def header(self) -> str:
        def ms(sec: float) -> str:
            return "{:.1f}".format(sec * 1000.0)

        end = self.ended if self.ended is not None else time.perf_counter()
        start = self.started if self.started is not None else self.t0
        parts = ["queue;dur=" + ms(start - self.t0),
                 "build;dur=" + ms(end - start),
                 "compute;dur=" + ms(max(end - start - self.blocked, 0.0))]
        if len(self._cpu) == 2:
            parts.append("cpu;dur=" + ms(self._cpu[1] - self._cpu[0]))
        with self._lock:
            legs = sorted(self.legs, key=lambda row: row[1])
        # " / " inside the description rather than commas: a comma in a quoted
        # desc is legal, but it is also what every hand-rolled reader of this
        # header splits the metrics on, the first one written for it included.
        for name, at, took, gated, locked, fetching, requests in legs:
            parts.append(
                '{};dur={};desc="at {} ms / gate {} ms / lock {} ms / fetch {} ms / {} req"'.format(
                    name, ms(took), ms(at).split(".")[0], ms(gated).split(".")[0],
                    ms(locked).split(".")[0], ms(fetching).split(".")[0], requests))
        return ", ".join(parts)


class _Legs:
    """Start fetches together, or run each where it is read.

    Sequential is the default and the scans keep it: a scan builds a snapshot
    for thirty names, and eight requests at once per name is the traffic that
    earns a rate limit. In that mode `get` makes the call at the point the
    build reads it, so a scan's order of calls is what it always was. Either
    way a leg's exception surfaces at `get`, inside whatever try the build
    already had around that call.
    """

    def __init__(self, parallel: bool, timings: Optional[_Timings] = None) -> None:
        self.parallel = parallel
        self.timings = timings
        self._legs: Dict[str, Any] = {}
        # A leg read a second time gets the first read's answer, or its exception again. The earnings date is read by
        # the volatility surface and again for "what matters next"; the second read found the leg gone (KeyError), so
        # /api/ticker lost next_earnings_date whenever the chain was complete, since 2026-10-13 (BUG-200, Phase 11).
        self._read: Dict[str, Tuple[bool, Any]] = {}

    def start(self, name: str, fn, *args, **kwargs) -> None:
        if self.timings is not None:
            fn = self.timings.wrap(name, fn)
        self._read.pop(name, None)
        self._legs[name] = (_LEG_POOL.submit(fn, *args, **kwargs) if self.parallel
                            else (fn, args, kwargs))

    def get(self, name: str) -> Any:
        if name in self._read:
            ok, value = self._read[name]
            if ok:
                return value
            raise value
        leg = self._legs.pop(name)
        began = time.perf_counter()
        try:
            if not self.parallel:
                fn, args, kwargs = leg
                value = fn(*args, **kwargs)
            else:
                value = leg.result()
        except Exception as exc:
            self._read[name] = (False, exc)
            raise
        finally:
            if self.timings is not None:
                self.timings.blocked += time.perf_counter() - began
        self._read[name] = (True, value)
        return value


def _upcoming(day: Any) -> Optional[str]:
    """A report date not yet past, else None. Yahoo keeps a report that has happened in its calendar until it posts the
    next one, so KO's of 2026-10-27 read as its next report, and as the event inside every expiry, on 2026-10-30
    (BUG-201). The provider's date stays unfiltered: Earnings this week shows the results of the week's past days."""
    if not day:
        return None
    return day if str(day)[:10] >= session_mod.market_today().isoformat() else None


def _report_timing_for_surface(ticker: str, event_date: Optional[str],
                               chain: Optional[pd.DataFrame]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """When in the day the next report comes, where Optic knows it, and the company's habit.

    Asked only when a listed expiry ends on the report date, the one case where
    the time of day moves a reading: that expiry spans a report before the open
    and not one after the close. Otherwise no lookup is made.

    The time the feed lists for a report still to come is a placeholder (see
    analytics/earnings._next_report), so the time is known only once the report
    is out, from its row with a reported EPS. Before then it is None, which the
    surface says as unknown. The habit, the same side of the session on the last
    three or four reports, rides along to be said beside it, never used for it.
    """
    if not event_date or chain is None or chain.empty or "expiry" not in chain:
        return None, None
    if event_date not in {str(e) for e in chain["expiry"].unique()}:
        return None, None
    try:
        history = YF_PROVIDER.earnings_history(ticker, limit=6) or []
    except Exception:                                             # noqa: BLE001
        return None, None
    timing = next((r["timing"] for r in history if str(r.get("date")) == event_date
                   and r.get("eps_reported") is not None and r.get("timing")), None)
    past = sorted((r for r in history if r.get("eps_reported") is not None and r.get("timing")
                   and r.get("date") and str(r["date"]) < event_date),
                  key=lambda r: str(r["date"]), reverse=True)[:4]
    usual = ({"timing": past[0]["timing"], "count": len(past)}
             if len(past) >= 3 and len({r["timing"] for r in past}) == 1 else None)
    return timing, usual


def _sector_confirm(ticker: str) -> Dict[str, Any]:
    prof = YF_PROVIDER.profile(ticker) or {}
    return sector_confirm_mod.build(YF_PROVIDER, ticker, prof.get("sector"))

# How near the price a chain has to reach before it is read at all.
CHAIN_NEAR_BAND = 0.15


def _chain_unusable(chain: Optional[pd.DataFrame], spot: Optional[float]) -> Optional[str]:
    """Why a chain the feed returned cannot be analysed, or None if it can.

    Outside market hours Yahoo serves the chain frozen rather than not at all.
    Measured on AAPL at 3am ET on 2026-10-07: 379 contracts, 167 of them struck
    within 15% of the $333.63 price, and not one of those 167 with a bid, an
    ask or any open interest; their implied volatilities were placeholders
    (0.125, 0.094, 0.25) and only the previous session's volume was real. The
    open interest that was left sat on deep in-the-money strikes from $5 to
    $110, so the chain read as a put wall at $20 "94% away", a gamma pin at
    $110, a $110 call recommended at $21,185 a contract and a skew from
    placeholder volatilities, all stated as positioning.

    So a chain is read only when something near the price is quoted or held:
    a bid, an ask, or open interest. Otherwise it is treated as no chain, with
    the reason, which is what the live site says at the same hour when the feed
    serves nothing at all. Near is 15% of the price, or a dollar for a stock
    under about seven, whose strikes can be a dollar apart."""
    if chain is None or chain.empty or not spot or spot <= 0 or "strike" not in chain:
        return None
    strikes = pd.to_numeric(chain["strike"], errors="coerce")
    band = max(spot * CHAIN_NEAR_BAND, 1.0)
    near = chain[(strikes - spot).abs() <= band]

    def positive(col: str) -> bool:
        if col not in near:
            return False
        return bool((pd.to_numeric(near[col], errors="coerce").fillna(0) > 0).any())

    if len(near) and (positive("bid") or positive("ask") or positive("open_interest")):
        return None
    if not len(near):
        return (
            "The option chain the feed returned has no strikes near the price: {:,} contracts "
            "struck from ${:,.2f} to ${:,.2f}, against ${:,.2f}. The options readings wait "
            "until the feed serves the whole chain."
        ).format(int(len(chain)), float(strikes.min()), float(strikes.max()), float(spot))
    return (
        "The option chain the feed returned has no quotes and no open interest near the "
        "price: none of the {:,} contracts within {:.0f}% of ${:,.2f} has a bid, an ask or "
        "an open position. The free feed serves the chain like this outside market hours, "
        "so the options readings wait until it is quoted again."
    ).format(int(len(near)), CHAIN_NEAR_BAND * 100, float(spot))



NEAR_TERM_MAX_DTE = 5
NEAR_TERM_MAX_EXPIRIES = 3


def _near_expiries(listed: Any, now: Optional[datetime] = None) -> List[str]:
    """Listed expiries 0 to NEAR_TERM_MAX_DTE days out, nearest first, that
    have not yet closed.

    An expiry settles at its 4:00pm ET close, but the ET calendar counts it 0
    days out until midnight and the clock floors its time left at an hour
    (vol_surface MIN_TAU). Left in until the feed drops it from the list, a
    settled expiry would read as the steepest gamma on the board."""
    if isinstance(listed, dict):
        listed = listed.get("available") or []
    now = now or datetime.now(timezone.utc)
    return [e for e in sorted(str(x) for x in (listed or []))
            if vol_surface_mod.expiry_close(e) > now
            and vol_surface_mod.expiry_dte(e, now) <= NEAR_TERM_MAX_DTE][:NEAR_TERM_MAX_EXPIRIES]


def _near_term_gex(ticker: str, chain: Optional[pd.DataFrame], swing_chain: Optional[pd.DataFrame],
                   spot: float, rate: float, div: float, main_read: Dict[str, Any],
                   now: Optional[datetime] = None) -> Dict[str, Any]:
    """Dealer gamma in the 0-5 day expiries the swing read leaves out.

    Same model, same assumption, same inputs; reported beside the main total
    rather than folded into it. `now` is the main read's clock, so the
    combined total adds two reads measured at one instant. Open interest is
    the previous session's, so a same-day (0DTE) position opened today is in
    none of it: for SPX-family products that is most of the day's volume
    (Cboe), which is why the share shown is of open positions, not of
    trading."""
    used = set(swing_chain["expiry"].astype(str).unique()) if (
        swing_chain is not None and not swing_chain.empty and "expiry" in swing_chain) else set()
    if chain is not None and not chain.empty and "expiry" in chain:
        chain = chain[~chain["expiry"].astype(str).isin(used)]
    near = sorted(chain["expiry"].astype(str).unique()) if chain is not None and not chain.empty else []
    if not near:
        return {"available": False, "reason": "no listed expiry 0 to {} days out beyond those already read".format(
            NEAR_TERM_MAX_DTE)}
    unusable = _chain_unusable(chain, spot)
    if unusable:
        return {"available": False, "reason": unusable}
    chain = vol_surface_mod.apply_clock(chain, now)
    chain = vol_surface_mod.apply_quotes(chain, now)
    chain = vol_surface_mod.resolve_surface(chain, spot, rate, div,
                                            american=vol_surface_mod.is_american(ticker))
    read = gex_mod.analyse(chain, spot, rate=rate, div=div, ticker=ticker)
    read.pop("_exposure_frame", None)
    if "error" in read:
        return {"available": False, "reason": read["error"]}
    near_gross = float((read.get("totals") or {}).get("gross_gex") or 0.0)
    main_gross = float((main_read.get("totals") or {}).get("gross_gex") or 0.0)
    share = round(near_gross / (near_gross + main_gross) * 100.0, 1) if near_gross + main_gross > 0 else None
    near_net = float((read.get("totals") or {}).get("net_gex") or 0.0)
    main_net = float((main_read.get("totals") or {}).get("net_gex") or 0.0)
    return {
        "available": True,
        "expiries": near,
        "net_gex": near_net,
        "gross_gex": near_gross,
        "share_of_gross_pct": share,
        "combined_net_gex": main_net + near_net,
        "regime": (read.get("regime") or {}).get("state"),
        "flip_point": (read.get("regime") or {}).get("flip_point"),
        "levels": read.get("levels"),
        "by_strike": (read.get("by_strike") or [])[:8],
        "note": ("Expiries 0 to {} days out, read separately from the main total. Open interest is the "
                 "previous session's, so positions opened and closed today, most of the day's 0DTE "
                 "trading in index options, are in none of it.").format(NEAR_TERM_MAX_DTE),
    }


def _swing_snapshot(
    ticker: str,
    expiries: Optional[List[str]],
    max_expiries: int,
    include_macro: bool,
    # Keyword-only, and that bar is load-bearing rather than tidy. Adding
    # `include_company` in front of `budget` silently rebound one caller's
    # budget argument onto the new flag -- `_run(_swing_snapshot, ticker,
    # wanted, max_expiries, macro, True, budget)` -- so /api/ticker passed
    # budget=None as include_company and the Dossier lost its fundamentals.
    # Nothing raised; production just started answering "not requested".
    *,
    include_earnings: bool = True,
    include_company: bool = True,
    # The canonical figures (app/figures): the Dossier and Compare ask for them here; Milo's tools read the same
    # ones through figures.for_ticker. Off by default because the alert checks build this snapshot for every
    # watched symbol on a schedule, and the company-facts document behind them is several megabytes from SEC.
    include_figures: bool = False,
    budget: Optional[float] = None,
    parallel: bool = False,
    timings: Optional[_Timings] = None,
) -> Dict[str, Any]:
    ticker = ticker.upper().strip()
    if timings is not None:
        timings.begin()

    legs = _Legs(parallel, timings)
    legs.start("quote", PROVIDER.quote, ticker)
    if include_figures:
        # the filings, beside every other fetch; 0.2 to 0.9s cold and cached a day (sec_facts.FACTS_TTL), so it
        # finishes inside the build's own seconds rather than after them
        legs.start("sec_figures", figures_mod.load_via, YF_PROVIDER, ticker)
    legs.start("hist", PROVIDER.history, ticker, period="2y", interval="1d")
    legs.start("news", news_mod.analyse, YF_PROVIDER, ticker)
    legs.start("expiries", PROVIDER.expirations, ticker)
    legs.start("chain", PROVIDER.options_chain, ticker, expiries=expiries,
               max_expiries=max_expiries)
    if include_macro:
        legs.start("macro", macro_mod.analyse, YF_PROVIDER)
    if include_earnings:
        legs.start("earnings", earnings_mod.momentum, YF_PROVIDER, ticker)
    legs.start("filings", filings_mod.recent, ticker)
    legs.start("sector", _sector_confirm, ticker)
    legs.start("earnings_date", YF_PROVIDER.earnings_date, ticker)
    # Read at the very end, by "what matters next", and started here: on a
    # fresh server it is the FRED calendar fetched cold, and inside the build's
    # own work it made `compute` 1.45s of a 1.9s first load (SNPS, 2026-09-28).
    legs.start("calendar", _macro_calendar_rows)
    # The company and earnings blocks' own fetches, started now rather than one
    # after another inside those blocks. They were the last two legs to finish:
    # fundamentals is five fetches in a row and could not start before the
    # quote, earnings momentum three. Profiled on cold symbols (SNAP, LYFT,
    # 2026-09-28) the company leg ran from 0.39s to 2.05s and the earnings leg
    # to 1.76s, with everything else done by 1.2s. The blocks themselves are
    # unchanged and find these in the provider's cache, or wait on the one
    # already in flight, so each is still one request.
    #
    # Only in parallel: nothing collects these, so a scan, which builds this
    # sequentially and runs a leg only when it reads it, never starts them.
    if legs.parallel:
        if include_company:
            legs.start("short_interest", YF_PROVIDER.short_interest, ticker)
            legs.start("insiders", YF_PROVIDER.insiders, ticker)
            legs.start("institutions", YF_PROVIDER.institutions, ticker)
        if include_company or include_earnings:
            legs.start("financials", YF_PROVIDER.financials, ticker)
            legs.start("earnings_history", YF_PROVIDER.earnings_history, ticker)
        if include_earnings:
            legs.start("estimates", YF_PROVIDER.estimates, ticker)

    quote = legs.get("quote")
    # The one leg that needs another's answer, started the moment it has it.
    if include_company:
        legs.start("company", fundamentals_mod.analyse, YF_PROVIDER, ticker, quote)
    hist = legs.get("hist")
    if hist is None or hist.empty:
        raise HTTPException(status_code=404, detail="No price data found for '{}'.".format(ticker))

    spot = quote.get("price") or float(hist["Close"].iloc[-1])
    div = quote.get("dividend_yield") or 0.0

    tech = technicals.analyse(hist)
    # Price-location structure: where price sits versus traded volume, the
    # session's pivots, the fast EMA fan, band width against its own history and
    # what the last few candles did. Separate from `tech` because that block
    # answers "what is momentum doing" and this one answers "where are we".
    # Refresh the forming bar from the live quote before deriving levels — the
    # history cache is 5 minutes but the quote is 30 seconds, and every read below
    # except the pivots moves with the last bar.
    session_date = datetime.now(timezone.utc).astimezone(session_mod.ET).date()
    live_hist = structure_mod.with_live_bar(hist, spot, session_date)
    close = live_hist["Close"] if "Close" in live_hist else None
    structure_read = {
        "volume_profile": structure_mod.volume_profile(live_hist),
        "pivots": structure_mod.floor_pivots(hist),
        "ema_stack": structure_mod.ema_stack(close) if close is not None else {"available": False},
        "bandwidth": structure_mod.bandwidth_rank(close) if close is not None else {"available": False},
        "candles": structure_mod.candle_patterns(live_hist),
    }
    news_read = legs.get("news")

    available_expiries = legs.get("expiries")
    near_list: List[str] = []
    # Only on the tab's own read (parallel): scans and watch checks never show
    # it, and a scan spending a fetch per index name is the rate-limit cost
    # _Legs exists to avoid.
    if parallel and ticker in gex_mod.INDEX_LIKE:
        near_list = _near_expiries(available_expiries)
        if near_list:
            legs.start("near_chain", PROVIDER.options_chain, ticker, expiries=near_list,
                       max_expiries=len(near_list))
    chain = legs.get("chain")

    gex_read: Dict[str, Any] = {}
    greeks_read: Dict[str, Any] = {}
    flow_read: Dict[str, Any] = {}
    naked_ideas: List[Dict[str, Any]] = []
    strategy_ideas: List[Dict[str, Any]] = []
    exposure: Optional[pd.DataFrame] = None

    partial = _chain_unusable(chain, spot)
    # No chain at all, said as one of two different things: the symbol lists
    # no options, or the feed listed expiries and then returned no chain for
    # them, which is how the free feed often answers outside market hours.
    if (chain is None or chain.empty) and not partial:
        listed = (available_expiries or {}).get("available") if isinstance(
            available_expiries, dict) else available_expiries
        if listed:
            partial = (
                "The feed lists {} expiries for {} but returned no chain for them just now. "
                "It often does this outside market hours; the options readings come back "
                "when it answers."
            ).format(len(listed), ticker)
    # The rate, the clock, the quotes and the volatility, before anything is
    # built on them (Options audit, 2026-10-13; see app/rates.py and
    # app/analytics/vol_surface.py for what each corrects). One clock serves
    # this read and the short-dated one beside it.
    rate_info = rates_mod.risk_free(YF_PROVIDER)
    rate = rate_info["rate"]
    clock = datetime.now(timezone.utc)
    surface: Dict[str, Any] = {"available": False}
    iv_rank: Dict[str, Any] = {"available": False}
    event_date = None
    if chain is not None and not chain.empty and not partial:
        try:
            event_date = _upcoming(legs.get("earnings_date"))
        except Exception:                                         # noqa: BLE001
            event_date = None
        if not event_date:
            # the quote's earnings field can be empty while the calendar has the date: AAPL's report-day pricing
            # was missing ("no scheduled report") while Earnings showed Nov 2 (audit 2026-10-22). The same
            # fallback the Contract Picker uses, to the first calendar date not yet past.
            try:
                today_et = datetime.now(session_mod.ET).date().isoformat()
                ahead = sorted(d for d in ((YF_PROVIDER.earnings_calendar(ticker) or {}).get("dates") or []) if str(d)[:10] >= today_et)
                event_date = str(ahead[0])[:10] if ahead else None
            except Exception:                                     # noqa: BLE001
                event_date = None
        chain = vol_surface_mod.apply_clock(chain, clock)
        chain = vol_surface_mod.apply_quotes(chain, clock)
        chain = vol_surface_mod.resolve_surface(chain, spot, rate, div,
                                                american=vol_surface_mod.is_american(ticker))
        timing, usual_timing = _report_timing_for_surface(ticker, event_date, chain)
        surface = vol_surface_mod.build(chain, spot, rate, div, event_date=event_date,
                                        timing=timing, usual_timing=usual_timing)
        iv30 = (surface.get("iv30") or {}).get("iv_pct")
        iv_history_mod.record(ticker, iv30)
        iv_rank = iv_history_mod.rank_for(ticker, iv30, YF_PROVIDER)
    # Implied against realised volatility over the year (DoltHub, when on).
    iv_hv = dolthub_vol_mod.iv_hv(ticker) if dolthub_vol_mod.enabled() else {"available": False}
    straddle_cal = straddle_cal_mod.for_symbol(ticker)
    # Whether today's options look cheap or dear, against what followed such
    # days across the DoltHub sample (derived from it, so behind its flag).
    iv_cheap = iv_cheap_mod.read(iv_rank, iv_hv) if dolthub_vol_mod.enabled() else {"available": False}
    if chain is not None and not chain.empty and not partial:
        gex_read = gex_mod.analyse(chain, spot, rate=rate, div=div, ticker=ticker)
        # Scaled to the stock's own trading: the hedge a 1% move would ask
        # for, as a share of an average day's dollar volume. A $1B GEX means
        # little for SPY and a great deal for a mid cap (the normalisation
        # Ni, Pearson, Poteshman & White and Baltussen et al. motivate).
        adv = (quote.get("avg_volume") or 0) * spot
        totals = gex_read.get("totals") if isinstance(gex_read, dict) else None
        if isinstance(totals, dict) and adv > 0:
            totals["pct_of_avg_dollar_volume"] = round(abs(totals.get("net_gex") or 0) / adv * 100.0, 2)
        # O1 (Options audit): the swing expiries start a week out, and on index
        # products most of the gamma sits in the 0-5 day expiries the read
        # skipped. They are read here as well, separately, so the main total
        # keeps its meaning and the short-dated share is visible.
        if near_list and isinstance(gex_read, dict) and "error" not in gex_read:
            try:
                gex_read["near_term"] = _near_term_gex(
                    ticker, legs.get("near_chain"), chain, spot, rate, div, gex_read, now=clock)
            except Exception as exc:                              # noqa: BLE001
                gex_read["near_term"] = {"available": False,
                                         "reason": "the short-dated chain could not be read ({})".format(
                                             type(exc).__name__)}
        exposure = gex_read.pop("_exposure_frame", None)
        if exposure is not None:
            greeks_read = greeks_panel.analyse(exposure, spot)
        flow_read = flow_mod.analyse(chain, spot)
    else:
        note = partial or (
            "No options chain available for {}. Equity/technical analysis only.".format(ticker))
        gex_read = {"error": note}
        flow_read = {"error": note}
        greeks_read = {"error": note}

    macro_read: Optional[Dict[str, Any]] = None
    if include_macro:
        try:
            macro_read = legs.get("macro")
        except Exception as exc:  # macro is supporting context, never fatal
            macro_read = {"error": "macro panel unavailable: {}".format(public_errors.public(exc))}

    call = swing.verdict(tech, gex_read, flow_read, news_read, spot)
    # O3 (Options audit): the read as it stood, kept once per symbol per
    # session day so whether it predicts anything can be measured later.
    try:
        signal_archive.record(
            ticker, spot, call, gex_read,
            strikes=(chain["strike"].tolist() if chain is not None and not chain.empty and not partial else ()),
            iv30=(surface.get("iv30") or {}).get("iv_pct") if isinstance(surface, dict) else None,
            # the macro read left the composite on 2026-10-24 (swing.WEIGHTS), so it is never in the score now
            macro_included=False, index_like=ticker in gex_mod.INDEX_LIKE)
    except Exception as exc:                                      # noqa: BLE001
        logging.getLogger("uvicorn.error").warning("signal archive: %s", exc)

    # The reason rides with the headline, so the Setup block can say why there
    # is no setup (a frozen overnight chain) rather than only that there is none.
    entry_plan: Dict[str, Any] = {
        "actionable": False,
        "headline": "No options readings right now." if partial else "No options chain available.",
        "reason": partial}
    if exposure is not None:
        naked_ideas = swing.build_naked_ideas(exposure, spot, call["stance"], tech,
                                              budget=budget)
        strategy_ideas = swing.build_strategy_ideas(
            exposure, spot, call["stance"], gex_read, tech,
            news=news_read, quote=quote, history=hist, provider=YF_PROVIDER,
            budget=budget,
        )
        entry_plan = entry_mod.build_plan(
            exposure, spot, call, tech, gex_read, news_read, rate=rate, div=div,
            history=hist, budget=budget,
        )
        # The term structure in the plan's IV block was the median IV of every
        # strike on an expiry ("inverted, earnings bid" for AAPL when at the
        # money it was flat): the surface's ATM reading replaces it.
        ivc = entry_plan.get("iv_context") if isinstance(entry_plan, dict) else None
        term = (surface or {}).get("term") or {}
        if isinstance(ivc, dict) and term.get("available"):
            ivc["term_structure"] = term.get("text")
            ivc["front_iv_pct"] = term.get("front_iv_pct")
            ivc["back_iv_pct"] = term.get("back_iv_pct")

    # Same argument as earnings_momentum below, and it was missed here because
    # this block is one call rather than three. Measured: fundamentals.analyse
    # is five provider fetches and 1.8s per ticker -- short interest, the
    # statements, earnings history, insider and institutional holdings. Over a
    # thirty-name shortlist that is 150 requests and about 54 seconds spent on
    # a block `consider_ticker` never opens: it reads verdict, technicals,
    # quote, entry_plan and ticker, and nothing else.
    company: Dict[str, Any] = {"available": False, "reason": "not requested"}
    if include_company:
        try:
            company = legs.get("company")
        except Exception as exc:  # company data is context, never fatal
            company = {"error": "fundamentals unavailable: {}".format(public_errors.public(exc))}

    # One value per financial figure, which every panel of this payload and every other surface prints
    # (owner's Handoff 1). A failure says so figure by figure; nothing falls back to another panel's number.
    figures_block: Optional[Dict[str, Any]] = None
    if include_figures:
        try:
            figures_block = figures_mod.resolve(ticker, quote, sec=legs.get("sec_figures"),
                                                financials=(company or {}).get("financials"))
        except Exception as exc:                                    # noqa: BLE001 - context, never fatal
            logging.getLogger("uvicorn.error").warning("figures for %s: %s", ticker, exc)
            figures_block = figures_mod.unavailable(
                ticker, "The figures could not be worked out just now ({}).".format(public_errors.public(exc)))

    # Shown on the Swing tab but never scored. Skipped for tracker scans: it costs
    # three more provider calls per ticker, and over a thirty-name shortlist that
    # is exactly the extra traffic that earns a rate limit — for a panel the
    # ledger doesn't read.
    earnings_momentum: Dict[str, Any] = {"available": False, "reason": "not requested"}
    if include_earnings:
        try:
            earnings_momentum = legs.get("earnings")
        except Exception as exc:
            earnings_momentum = {"available": False,
                                 "reason": "earnings momentum unavailable: {}".format(public_errors.public(exc))}

    if _realtime_chain():
        data_caveat = (
            "Quote and options chain are real-time via Tradier. Greeks are computed locally via "
            "Black-Scholes with a {} risk-free rate. Company fundamentals and news still come "
            "from yfinance and are not real-time.".format(rate_info["label"])
        )
    else:
        data_caveat = (
            "{} Greeks are computed locally via Black-Scholes with a {} risk-free rate.".format(
                delays_mod.quote_sentence(), rate_info["label"])
        )

    payload = {
        "ticker": ticker,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "data_source": PROVIDER.name,
        "data_caveat": data_caveat,
        # the bars behind the technicals, when the feed did not answer and the last ones read stood in (Phase 09, S02)
        "bars_stale_since": (getattr(hist, "attrs", None) or {}).get("stand_in_since"),
        # the dividend carry every implied volatility and greek is solved with: a missing yield is priced as none, and
        # says so rather than passing for a fact (Phase 09, the zero-fallback audit)
        "carry": {"dividend_yield": div, "assumed_none": quote.get("dividend_yield") is None},
        "quote": quote,
        "verdict": call,
        "technicals": tech,
        "structure": structure_read,
        # From `hist`, not `live_hist`. A forming bar has no completed high or
        # low, and letting it stand as a pivot would invent structure that
        # vanishes at the close.
        "patterns": patterns_mod.analyse(hist, spot=spot),
        "gex": gex_read,
        "vol_surface": surface,
        "iv_rank": iv_rank,
        "iv_hv": iv_hv,
        "straddle_calibration": straddle_cal,
        "iv_cheapness": iv_cheap,
        "rate": rate_info,
        "liquidity_method": liquidity_mod.method(),
        "greeks": greeks_read,
        "flow": flow_read,
        "news": news_read,
        "entry_plan": entry_plan,
        "company": company,
        "earnings_momentum": earnings_momentum,
        "naked_ideas": naked_ideas,
        "strategy_ideas": strategy_ideas,
        # The cost limit these were built against, echoed so the page describes
        # the limit the server applied and not whatever this browser holds now:
        # the reader can change it while the request is in the air.
        "budget": budget if budget is not None and budget > 0 else None,
        "macro": macro_read,
        "disclaimer": legal.SHORT,
        "disclaimer_area": legal.AREAS["swing"],
        "expiries": {
            "available": available_expiries,
            "used": sorted(chain["expiry"].unique().tolist()) if chain is not None and not chain.empty else [],
        },
    }
    if figures_block is not None:
        payload["figures"] = figures_block
    # Built last, from the finished payload, so an argument can cite any panel on
    # the page and cannot drift from the numbers it quotes.
    payload["cases"] = cases_mod.build(payload)
    # What has to hold through the close to keep the overnight trend read.
    payload["close_defence"] = defence_mod.for_swing(payload)
    # The company's own recent disclosures. Primary source, and the 8-K item
    # codes are the filer's classification rather than an interpretation.
    payload["filings"] = legs.get("filings")
    # Days to expiry, so the dealer-gamma and charm readings can be read against
    # the date they unwind on rather than in isolation.
    payload["expiry_context"] = expiries_mod.context()
    # Whether the group around this name agrees with it. Sector context is the
    # weakest of the claims made about a setup, so it is reported beside the
    # per-name analysis rather than folded into the score.
    try:
        payload["sector_confirm"] = legs.get("sector")
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning(
            "sector confirmation unavailable for %s: %s", ticker, exc)

    # The three answers the asset page leads with, built last from the finished
    # payload for the same reason `cases` is: they cite other panels, so they
    # must not be able to disagree with the numbers those panels show.
    #
    # No AI call in any of them. The writers are capped at thirty calls an hour
    # and these have to render on every page load for every symbol, so all three
    # are derived from fields already in this dict.
    # The evaluation is a multi-symbol backtest and far too slow to run inside a
    # ticker load, so the skill note is filled by the client from /api/evaluate
    # when that panel's data is already in hand. Until then the note says the
    # blend has not been measured on this run, which is true.
    payload["pulse"] = pulse_mod.pulse(payload, None)
    payload["why"] = pulse_mod.why(payload)
    # The next earnings date, which is nowhere else in this payload:
    # company.earnings_history is past prints and earnings_momentum carries no
    # date at all. It is the largest scheduled risk a holder has, so "what
    # matters next" without it would be missing the obvious answer. Cached by
    # the provider and best-effort, like the calendar.
    try:
        payload["next_earnings_date"] = _upcoming(legs.get("earnings_date"))
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning(
            "next earnings date unavailable for %s: %s", ticker, exc)
    payload["whats_next"] = pulse_mod.whats_next(payload, legs.get("calendar"))
    # The layer above the eight options panels. Same reasoning as `why`: the
    # workings were all present and the summary was not.
    payload["options_brief"] = pulse_mod.options_brief(payload)
    # Last, because it reads pulse, why, news, quote, gex and technicals and
    # turns them into the sentence the panel leads with. Ordering is load-
    # bearing: built before `why` it would have no attribution to name, and the
    # lede would degrade to the bare price move on every symbol.
    payload["digest"] = pulse_mod.digest(payload)
    return payload


def _macro_calendar_rows() -> List[Dict[str, Any]]:
    """Upcoming scheduled macro releases, for "what matters next".

    events.upcoming() is the same calendar the Read tab draws, already cached
    and already filtered to a horizon, so this borrows it rather than fetching
    the agencies again.

    Best-effort by design: a missing calendar drops the macro rows from the
    section, it does not fail the page. The section states what it found, so
    losing a leg is visible rather than silent.
    """
    try:
        data = events_mod.upcoming()
        return (data or {}).get("events") or []
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("macro calendar unavailable: %s", exc)
        return []


# -------------------------------------------------------------------- routes


# What is actually running, and since when.
#
# Without this there is no way to answer "did my push deploy?" from outside the
# hosting dashboard. Trying to infer it from the asset version does not work:
# that stamp comes from the mtimes of the files in static/, so a commit that
# touches only Python or documentation leaves it unchanged and an unchanged
# stamp is indistinguishable from a deploy that never happened.
#
# Railway injects RAILWAY_GIT_COMMIT_SHA at build time; the other platforms in
# this repo have their own names for it. Absent all of them (a local run) this
# reports "dev", which is the honest answer rather than a guess.
# A function rather than a module constant so it can be tested by setting the
# environment, without reloading app.main — reloading re-registers every startup
# hook and floods the suite with warnings.
def _build_info_commit() -> Optional[str]:
    """The commit the deploy wrote to build-info/commit, or None.

    The evaluation copy ships with `railway up` from a clean clone, which sets none of the platform variables,
    so /api/health said "dev" for a build that was not. Read once; anything that is not 7 to 40 hex characters is ignored."""
    global _BUILD_INFO_CACHE
    if _BUILD_INFO_CACHE is _UNREAD:
        value = None
        try:
            raw = (Path(__file__).resolve().parent.parent / "build-info" / "commit").read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[0-9a-fA-F]{7,40}", raw):
                value = raw[:12].lower()
        except (OSError, UnicodeDecodeError):
            value = None
        _BUILD_INFO_CACHE = value
    return _BUILD_INFO_CACHE


_UNREAD: Any = object()
_BUILD_INFO_CACHE: Any = _UNREAD


def deployed_commit() -> str:
    return (os.environ.get("RAILWAY_GIT_COMMIT_SHA")
            or os.environ.get("SOURCE_VERSION")          # Render
            or os.environ.get("FLY_MACHINE_VERSION")     # Fly
            or _build_info_commit()                      # written by the deploy (build-info/README.md)
            or "dev")[:12]


_BOOTED_AT = datetime.now(timezone.utc)


def _assistant_status() -> Dict[str, Any]:
    """`ai.available()`, which knows a credential is present, corrected by
    what Anthropic said about it at the last check."""
    status = ai.available()
    if status.get("enabled") is True and ai.key_refused():
        status = {**status, "enabled": False, "key_refused": True,
                  "hint": ("Anthropic refused the configured key at the last check, so it "
                           "may be revoked, expired or without access. Replace "
                           "ANTHROPIC_API_KEY on the server.")}
    return status


def _operator(request: Request) -> bool:
    """Whether this caller is the terminal's operator; the accounts database down reads as a visitor."""
    try:
        return bool(auth_deps.is_admin(request))
    except Exception:                                   # noqa: BLE001
        return False


@app.get("/api/health")
async def health(request: Request) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    public = {
        "status": "ok",
        "provider": PROVIDER.name,
        # Tradier's sandbox serves the same API fifteen minutes late, so a
        # sandbox token is not a real-time feed and the page must not say so.
        "realtime_chain": _realtime_chain(),
        "server_time": now.isoformat(),
        # The commit and uptime stay public: the repository is public, publish.sh reads `commit` to see a deploy land,
        # and DEPLOY.md reads `uptime_seconds` to tell a crashloop from a deploy (BUG-181, Phase 11)
        "commit": deployed_commit(),
        # Uptime is the other half of the question. A process that restarted
        # minutes ago either just deployed or is crash-looping, and both are
        # things you want to see rather than infer.
        "booted_at": _BOOTED_AT.isoformat(),
        "uptime_seconds": int((now - _BOOTED_AT).total_seconds()),
        # Which front end the public gets, and the one setting that changes it (app/frontend.py), so a deploy that
        # switched it is visible from outside; and whether the three usage signals are being recorded (app/usage.py)
        "frontend": {"active": frontend.active(), "classic": frontend.classic_on(), "setting": frontend.CLASSIC_SETTING},
        "usage_capture": usage_mod.capture_on(),
    }
    # Round three's modes (billing, legal text, alert delivery, the chart feed's history limit, Milo's off-topic set),
    # each reported by the module that decides it (app/health_extra.py)
    public["modes"] = health_extra.snapshot(operator=_operator(request))
    assistant = _assistant_status()
    # Where the AI credential comes from, whether Anthropic refused it and the migrations are the operator's
    # diagnostics: a visitor gets whether Milo is on, nothing more (BUG-052, Phase 10)
    if not _operator(request):
        on = bool(assistant.get("enabled"))
        # a reason in the visitor's words when Milo is off (Classic's greeting reads `hint`); the operator's is theirs
        return {**public, "assistant": {"enabled": on} if on else {"enabled": False, "hint": "the people running this terminal have not switched me on."}}
    return {
        **public,
        "assistant": assistant,
        "accounts": _accounts_health(),
    }


def _realtime_chain() -> bool:
    """Tradier's chain is real-time when it is configured; its sandbox serves the same API fifteen minutes late."""
    return PROVIDER.name == "tradier" and "sandbox." not in str(getattr(PROVIDER, "base", ""))


@app.get("/api/delays")
async def delays() -> Dict[str, Any]:
    """How delayed each source is, from app/delays.py: every page labels prices from this (Handoff 4)."""
    return delays_mod.public(realtime_chain=_realtime_chain(), chain_provider="Tradier")


def _accounts_health() -> Dict[str, Any]:
    """Whether the accounts schema is where the code expects it.

    Here because the migration runner fires on boot inside a try/except that
    logs and carries on, which is right (a broken accounts database must not
    take down a terminal whose research endpoints all work without one) and
    leaves no way to observe the outcome from outside. Adding a table and
    deploying it, the only available check was that the new endpoints returned
    401 to a guest, and that is `require_user` answering before any query runs:
    it proves the route is registered and says nothing about the table.

    Same idea as `feeds.CONTACT_OK`, which exists so a missing address shows up
    as configuration rather than as a broken section.

    Version numbers only. The migration list is in a public repository already,
    so this discloses nothing, and it stops short of any row count or column
    name so it cannot become a schema dump.
    """
    try:
        applied = accounts_db.applied()
        return {
            "ready": applied == [m[0] for m in accounts_db.MIGRATIONS],
            "applied": applied,
            "known": [m[0] for m in accounts_db.MIGRATIONS],
        }
    except Exception as exc:
        # Never the reason /api/health fails. Health saying "I could not tell"
        # is useful; health 500ing because a side question raised is not.
        return {"ready": False, "error": type(exc).__name__}


@app.get("/api/ticker/{ticker}")
async def ticker_analysis(
    ticker: str,
    response: Response,
    expiries: Optional[str] = Query(None, description="Comma-separated YYYY-MM-DD expiries"),
    max_expiries: int = Query(4, ge=1, le=10),
    macro: bool = Query(True, description="Include the macro regime panel"),
    budget: Optional[float] = Query(
        None, ge=0, le=1_000_000,
        description="Most one contract may cost, in dollars. Omitted means no filter."),
) -> Dict[str, Any]:
    """Full swing-trading analysis for one ticker.

    `budget` is what the reader can place on one contract, not their account
    size. An option is quoted per share and bought in hundreds, so the number in
    the chain is a hundredth of what leaves the account, and that multiplication
    is exactly the step that gets skipped. Omitted by default: the figure is the
    reader's own business and nothing here should assume one.
    """
    wanted = [e.strip() for e in expiries.split(",") if e.strip()] if expiries else None
    _KEEP_WARM["read_at"] = time.time()
    timings = _Timings()
    payload = await _run(_swing_snapshot, ticker, wanted, max_expiries, macro,
                         include_earnings=True, include_figures=True, budget=budget, parallel=True,
                         timings=timings)
    # After the snapshot, not inside it, and onto a copy of the quote. The
    # payload is built fresh per request but its `quote` is the provider's
    # cached dict itself -- `_cached` returns the stored object, not a copy --
    # so attaching in place would write tonight's price into the shared cache.
    # Off the event loop because it is a network call, and a no-op outside the
    # overnight session: the window check comes first and costs no request.
    await _run(_with_overnight, payload)
    timings.finish()
    response.headers["Server-Timing"] = timings.header()
    return payload


def _with_overnight(payload: Dict[str, Any]) -> None:
    """Attach tonight's overnight print to the payload's quote, if there is one.

    Never raises into the request. See app/providers/overnight.py for the
    source, why it was chosen, and what it is not."""
    try:
        started = session_mod.overnight_started_at()
        if not started:
            return
        quote = (payload or {}).get("quote")
        symbol = str((payload or {}).get("ticker") or "").upper()
        if not isinstance(quote, dict) or not symbol:
            return
        found = overnight_mod.quotes([symbol]).get(symbol)
        own = dict(quote)                  # never the cached object; see above
        if overnight_mod.attach(own, started, found):
            payload["quote"] = own
    except Exception as exc:                              # noqa: BLE001
        logging.getLogger("optic").info("overnight print skipped: %s", exc)


@app.get("/api/quote/{ticker}")
async def quick_quote(ticker: str, response: Response) -> Dict[str, Any]:
    """The price and the name, ahead of the full analysis.

    /api/ticker is several seconds on a symbol's first load, and the Dossier's
    header strip only needs this much of it. PROVIDER.quote is the same cached
    call the build starts with, so asking for it first costs nothing: the
    build's own quote is then served from the cache this filled.
    """
    _KEEP_WARM["read_at"] = time.time()
    timings = _Timings()

    def build() -> Dict[str, Any]:
        timings.begin()
        sym = ticker.upper().strip()
        try:
            quote = timings.wrap("quote", PROVIDER.quote)(sym)
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").info("quick quote for %s: %s", sym, exc)
            # the source failing is not the symbol being unknown: the watchlist and alerts refuse only the second
            return {"ticker": sym, "available": False, "unreachable": True}
        if not quote or quote.get("price") is None:
            return {"ticker": sym, "available": False}
        return {"ticker": sym, "available": True, "quote": quote}
    body = await _run(build)
    timings.finish()
    response.headers["Server-Timing"] = timings.header()
    return body


@app.get("/api/earnings/{ticker}")
async def earnings_panel(ticker: str) -> Dict[str, Any]:
    """Earnings panel: consensus, surprise history with price reactions, estimate
    revisions, reported and forecast growth, and what the options market charges
    for the event.

    PROVIDER supplies the chain (the implied-move calculation benefits from a
    real-time quote); YF_PROVIDER supplies estimates and statements, which
    Tradier doesn't carry at all.
    """
    def build() -> Dict[str, Any]:
        ticker_u = ticker.upper().strip()
        quote = PROVIDER.quote(ticker_u)
        result = earnings_mod.analyse(PROVIDER, YF_PROVIDER, ticker_u, quote, rate=_rate())
        result["generated_at"] = datetime.now(timezone.utc).isoformat()
        return result

    return await _run(build)


# ------------------------------------------------------- research framework
#
# Four separate conclusions about one company (app/research/): business
# quality and valuation for the long term, the swing setup, and the earnings
# view before or after a release, plus where they agree. Deterministic, no
# model call, so nothing here spends credit. A pre-earnings read stores an
# immutable forecast (one per ticker, release and day), which is how the
# forecasts can be scored later without hindsight.
_FRAMEWORK_MODES = ("combined", "long_term", "swing", "pre_earnings", "post_earnings", "earnings")


@app.get("/api/framework/{ticker}")
async def framework_panel(ticker: str, mode: str = "combined") -> Dict[str, Any]:
    sym = ticker.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    if mode not in _FRAMEWORK_MODES:
        raise HTTPException(status_code=400, detail="mode must be one of " + ", ".join(_FRAMEWORK_MODES))
    return await _run(research_service.build, PROVIDER, YF_PROVIDER, sym, mode, rate=_rate())


@app.get("/api/framework/{ticker}/forecasts")
async def framework_forecasts(ticker: str) -> Dict[str, Any]:
    """The saved pre-earnings forecasts for one ticker, oldest reasoning
    untouched, with any recorded outcome beside it."""
    rows = await _run(research_forecasts.history, ticker.upper().strip(), 20)
    return {"ticker": ticker.upper().strip(), "forecasts": rows,
            "note": "Saved before each release's cutoff and never edited; outcomes are separate records."}


@app.get("/api/framework-quality")
async def framework_quality() -> Dict[str, Any]:
    """How the saved forecasts have done, each prediction type separately."""
    return await _run(research_forecasts.quality)


@app.get("/api/framework-policy")
async def framework_policy() -> Dict[str, Any]:
    """Every rule the framework grades with, its value, and what kind of claim it is."""
    cur = research_policy.current()
    return {"version": cur["version"], "changed": cur["changed"], "ignored": cur["ignored"],
            "rules": [research_policy.describe(k, cur["values"]) for k in research_policy.RULES]}


def _earnings_brief_facts(ticker_u: str) -> Dict[str, Any]:
    """The figures a pre-earnings brief is written from: the panel's own, the
    company's recent filings, and its sector and industry. Free: no model."""
    quote = PROVIDER.quote(ticker_u)
    facts = earnings_mod.analyse(PROVIDER, YF_PROVIDER, ticker_u, quote, rate=_rate())

    # What the company has actually filed. This is the only source here for
    # corporate events, and it is a primary one — an 8-K item code is the
    # filer's own classification. Without it the brief could only discuss
    # estimates, which is not "what the company has been doing".
    try:
        facts["filings"] = filings_mod.recent(ticker_u, limit=8)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning(
            "earnings brief: filings unavailable for %s: %s", ticker_u, exc)

    # Sector and industry, so the brief can place the company. Explicitly not
    # the business summary: it is marketing copy of unknown vintage, and a
    # model handed it will paraphrase it as though it were current fact.
    try:
        prof = YF_PROVIDER.profile(ticker_u) or {}
        facts["profile"] = {k: prof.get(k) for k in
                            ("name", "sector", "industry", "employees", "country", "kind_label")
                            if prof.get(k) is not None}
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning(
            "earnings brief: profile unavailable for %s: %s", ticker_u, exc)
    return facts


def _brief_symbol(ticker: str) -> str:
    sym = (ticker or "").upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    return sym


def _served_brief(brief: Dict[str, Any], ticker_u: str) -> Dict[str, Any]:
    out = dict(brief)
    out["ticker"] = ticker_u
    out["generated_at"] = out.get("generated_at") or datetime.now(timezone.utc).isoformat()
    return out


@app.get("/api/earnings/{ticker}/brief")
async def earnings_brief(ticker: str) -> Dict[str, Any]:
    """The pre-earnings brief already written for this report, or why there is none.

    Reads only. It wrote one on a cache miss for anyone who opened an Earnings
    tab, with no account and no allowance, so every resolvable ticker was one
    paid call every six hours to whoever asked (readiness audits of 2026-10-23
    and 2026-10-26). Writing is POST below, behind the assistant's allowance.

    Split from /api/earnings deliberately. The panel's own numbers are computed
    locally in well under a second; a model call is neither that fast nor that
    reliable, and blocking the whole panel on it would mean a slow assistant makes
    the fast data look slow too. Every number the brief discusses is already
    visible above it, so when there is none the reader loses commentary, not
    information.
    """
    ticker_u = _brief_symbol(ticker)

    def read() -> Dict[str, Any]:
        facts = _earnings_brief_facts(ticker_u)
        kept = ai.kept_earnings_brief(ticker_u, facts)
        if kept and kept.get("available") is True:
            return _served_brief(kept, ticker_u)
        enabled = ai.available().get("enabled") is True
        full = ai.open_write_full("earnings") if enabled else None
        return {"available": False, "written": False, "can_write": enabled and not full, "ticker": ticker_u,
                "reason": (full if full else
                           "No brief has been written for this report yet. Writing one uses one "
                           "Milo message, and it is then kept for six hours for every reader."
                           if enabled else
                           "The assistant is not configured, so there is no written brief. "
                           "Every figure it would discuss is on the panel above.")}
    return await _run(read)


@app.post("/api/earnings/{ticker}/brief")
async def write_earnings_brief(ticker: str, request: Request) -> Dict[str, Any]:
    """Write the pre-earnings brief, when the reader asks.

    In this order, so a refused request spends nothing: a brief already kept is
    served without touching the allowance; a write of the same brief already in
    flight is waited for and served; the server's daily ceiling on new briefs
    (ai.OPEN_WRITE_LIMITS) is checked; only then the reader's assistant
    allowance (`_spend_guard`: an account, its daily messages, the hourly burst
    cap), and inside the writer one write per report at a time. Two requests
    arriving in the same instant can still both pass the in-flight check; the
    second then waits on the writer's lock and is served the first's brief."""
    ticker_u = _brief_symbol(ticker)
    auth_deps.csrf_guard(request)
    facts = await _run(_earnings_brief_facts, ticker_u)
    kept = ai.kept_earnings_brief(ticker_u, facts)
    if kept and kept.get("available") is True:
        return _served_brief(kept, ticker_u)
    # Another reader's write of this brief in flight: wait for it rather than
    # charge this reader for the same piece.
    if ai.earnings_write_in_flight(ticker_u, facts):
        kept = await _run(ai.wait_for_earnings_write, ticker_u, facts)
        if kept and kept.get("available") is True:
            return _served_brief(kept, ticker_u)
    # The server's daily ceiling, before the reader's allowance: a refusal
    # here used to cost them a Milo message for nothing.
    full = ai.open_write_full("earnings")
    if full:
        return {"available": False, "written": False, "ticker": ticker_u, "refused": "daily_ceiling",
                "reason": full}
    _spend_guard(request)
    _count_question(request, "earnings_brief")
    brief = await _run(ai.write_earnings_brief, ticker_u, facts)
    # `available is not True`, not `not brief`. These writers now return a
    # dict explaining a failure instead of None, and a dict is truthy — a
    # falsiness check would sail past the guard and return the failure
    # payload with a ticker and a timestamp attached to it.
    if not brief or brief.get("available") is not True:
        status = ai.available()
        return {"available": False, "written": False, "ticker": ticker_u,
                "refused": (brief or {}).get("refused"),
                "reason": ("The assistant is not configured, so there is no written "
                           "brief. Every figure it would discuss is on the panel above."
                           if status.get("enabled") is not True else
                           (brief or {}).get("reason")
                           or "The brief could not be written on this attempt. The "
                              "panel's own numbers are unaffected.")}
    return _served_brief(brief, ticker_u)


def _options_frame(ticker: str, expiries: Optional[List[str]], max_expiries: int):
    """Quote, rate and a chain on the corrected inputs (clock, quotes, IV,
    greeks), shared by the raw chain and the research endpoints so all three
    read one set of numbers."""
    quote = PROVIDER.quote(ticker)
    spot = quote.get("price")
    if spot is None:
        raise HTTPException(status_code=404, detail="No quote for '{}'.".format(ticker))
    chain = PROVIDER.options_chain(ticker, expiries=expiries, max_expiries=max_expiries)
    if chain is None or chain.empty:
        if chain is not None and chain.attrs.get("unread"):
            raise HTTPException(status_code=503, detail=_UNREAD_OPTIONS.format(ticker))
        raise HTTPException(status_code=404, detail="No options chain for '{}'.".format(ticker))
    div = quote.get("dividend_yield") or 0.0
    rate_info = rates_mod.risk_free(YF_PROVIDER)
    chain = vol_surface_mod.apply_clock(chain)
    chain = vol_surface_mod.apply_quotes(chain)
    chain = vol_surface_mod.resolve_surface(chain, spot, rate_info["rate"], div,
                                            american=vol_surface_mod.is_american(ticker))
    frame = gex_mod.compute_exposure(chain, spot, rate=rate_info["rate"], div=div, ticker=ticker)
    frame.attrs.update(chain.attrs)
    return quote, float(spot), float(div), rate_info, frame


def _ex_dividend(ticker: str) -> Optional[str]:
    """The next ex-dividend date the feed knows, or None."""
    try:
        info = YF_PROVIDER._info(ticker) or {}
    except Exception:                                             # noqa: BLE001
        return None
    raw = info.get("exDividendDate")
    if not raw:
        return None
    try:
        day = datetime.fromtimestamp(float(raw), tz=timezone.utc).date()
    except (TypeError, ValueError, OSError):
        return None
    return day.isoformat()


@app.get("/api/chain/{ticker}")
async def raw_chain(
    ticker: str,
    expiries: Optional[str] = Query(None),
    max_expiries: int = Query(2, ge=1, le=10),
) -> Dict[str, Any]:
    """Greek-annotated option chain — the raw table behind the panels."""
    wanted = [e.strip() for e in expiries.split(",") if e.strip()] if expiries else None

    def build() -> Dict[str, Any]:
        quote, spot, div, rate_info, frame = _options_frame(ticker.upper(), wanted, max_expiries)
        cols = [
            "contract", "expiry", "dte", "strike", "is_call", "bid", "ask", "mid", "last",
            "volume", "open_interest", "iv", "delta", "gamma", "vega", "theta", "gex", "dex",
            "spread_pct", "quote_state", "mark_source", "iv_source", "iv_feed",
        ]
        present = [c for c in cols if c in frame.columns]
        table = frame[present].replace({float("nan"): None})
        return {
            "ticker": ticker.upper(),
            "spot": spot,
            "rate": rate_info,
            "rows": table.to_dict(orient="records"),
        }

    return await _run(build)


# A failed read of the options feed, said as one: "No listed options" for NVDA
# after a refused request told the reader a liquid name has no options.
_UNREAD_OPTIONS = ("The options data for '{}' did not come back from the data source just now. "
                   "Try again in a minute.")


def _listed_expiries(ticker: str) -> List[str]:
    got = PROVIDER.expirations(ticker)
    if isinstance(got, dict):
        got = got.get("available") or []
    listed = sorted(str(e) for e in (got or []))
    # the provider's marked empty list, kept, so the caller can say which kind of nothing it is
    return listed if listed or not getattr(got, "unread", False) else got


def _no_listed_options(sym: str, listed: List[str]) -> HTTPException:
    if getattr(listed, "unread", False):
        return HTTPException(status_code=503, detail=_UNREAD_OPTIONS.format(sym))
    return HTTPException(status_code=404, detail="No listed options for '{}'.".format(sym))


def _default_expiry(listed: List[str], target_days: int = 30) -> Optional[str]:
    """The listed expiry nearest a month out, at least a week away when one is."""
    if not listed:
        return None
    dated = [(e, vol_surface_mod.expiry_dte(e)) for e in listed]
    usable = [x for x in dated if x[1] >= 7] or dated
    return min(usable, key=lambda x: abs(x[1] - target_days))[0]


@app.get("/api/options/{ticker}/picker")
async def options_picker(
    ticker: str,
    thesis: str = Query("bull", pattern="^(bull|bear)$"),
    hold_days: int = Query(30, ge=1, le=365),
    max_premium: float = Query(500.0, gt=0, le=1_000_000),
    target: Optional[float] = Query(None, gt=0),
    invalidation: Optional[float] = Query(None, gt=0),
    through_event: bool = Query(False),
) -> Dict[str, Any]:
    """Up to three contracts that fit a stated plan, or none, with why
    (app/analytics/contract_picker.py). Reads the same chain as the research
    table; nothing is sent anywhere and nothing is saved."""
    sym = ticker.upper().strip()

    def build() -> Dict[str, Any]:
        listed = _listed_expiries(sym)
        if not listed:
            raise _no_listed_options(sym, listed)
        usable = [e for e in listed if vol_surface_mod.expiry_dte(e) >= hold_days + contract_picker_mod.EXPIRY_BUFFER_DAYS][:3]
        plan = {"thesis": thesis, "hold_days": hold_days, "max_premium": max_premium, "target": target,
                "invalidation": invalidation, "through_event": through_event}
        today = datetime.now(timezone.utc).astimezone(session_mod.ET).date()
        if not usable:
            return {"available": True, "picks": [], "plan": plan, "considered": 0,
                    "why_none": "No listed expiry is at least {} days after a {}-day hold.".format(
                        contract_picker_mod.EXPIRY_BUFFER_DAYS, hold_days)}
        quote, spot, div, rate_info, frame = _options_frame(sym, usable, len(usable))
        frames = {e: frame[frame["expiry"] == e] for e in usable}
        earn, timing = None, None
        try:
            earn = YF_PROVIDER.earnings_date(sym)
        except Exception:                                         # noqa: BLE001
            earn = None
        if not earn:
            # the calendar call answers when the short date lookup does not (and is cached apart)
            try:
                dates = (YF_PROVIDER.earnings_calendar(sym) or {}).get("dates") or []
                earn = str(dates[0])[:10] if dates else None
            except Exception:                                     # noqa: BLE001
                earn = None
        out = contract_picker_mod.pick(frames, spot, rate_info["rate"], div, plan, today, earn, timing, sym,
                                       american=vol_surface_mod.is_american(sym), ex_dividend=_ex_dividend(sym))
        out.update({"ticker": sym, "expiries": usable, "rate": rate_info,
                    "fetched_at": str(frame["fetched_at"].iloc[0]) if "fetched_at" in frame and len(frame) else None,
                    "quote_note": delays_mod.chain_sentence(_realtime_chain())})
        return out

    return await _run(build)


@app.get("/api/options/{ticker}/research")
async def options_research(
    ticker: str,
    expiry: Optional[str] = Query(None),
    side: str = Query("call", pattern="^(call|put)$"),
    delta_lo: float = Query(0.0, ge=0.0, le=1.0),
    delta_hi: float = Query(1.0, ge=0.0, le=1.0),
    max_spread: Optional[float] = Query(None, ge=0.0, le=500.0),
    min_oi: float = Query(0.0, ge=0.0),
    include_unquoted: bool = Query(False),
) -> Dict[str, Any]:
    """Contracts for one expiry and side, filtered the way the reader asks.

    No ranking and no pick: a table with each contract's cost, breakeven,
    decay, volatility exposure, model chance of finishing in the money and
    liquidity grade, plus what happens before the expiry (Options audit,
    2026-10-13). See app/analytics/contracts.py."""
    sym = ticker.upper().strip()

    def build() -> Dict[str, Any]:
        listed = _listed_expiries(sym)
        if not listed:
            raise _no_listed_options(sym, listed)
        exp = expiry if expiry in listed else _default_expiry(listed)
        quote, spot, div, rate_info, frame = _options_frame(sym, [exp], 1)
        partial = _chain_unusable(frame, spot)
        tbl = option_contracts_mod.table(frame, spot, rate_info["rate"], div, side=side, expiry=exp,
                                  delta_lo=min(delta_lo, delta_hi), delta_hi=max(delta_lo, delta_hi),
                                  max_spread_pct=max_spread, min_oi=min_oi,
                                  include_unquoted=include_unquoted,
                                  american=vol_surface_mod.is_american(sym))
        summary = vol_surface_mod.expiry_rows(frame, spot, rate_info["rate"], div)
        earn = None
        try:
            earn = YF_PROVIDER.earnings_date(sym)
        except Exception:                                         # noqa: BLE001
            earn = None
        today = datetime.now(timezone.utc).astimezone(session_mod.ET).date()
        return {
            "ticker": sym,
            "spot": spot,
            "expiry": exp,
            "side": side,
            "listed_expiries": [{"expiry": e, "dte": vol_surface_mod.expiry_dte(e),
                                 "monthly": option_contracts_mod.is_monthly(e)} for e in listed],
            "filters": {"delta_lo": delta_lo, "delta_hi": delta_hi, "max_spread": max_spread,
                        "min_oi": min_oi, "include_unquoted": include_unquoted},
            "unusable": partial,
            "summary": summary[0] if summary else None,
            "events": option_contracts_mod.events(exp, today, earn, None, _ex_dividend(sym),
                                           index_like=sym in gex_mod.INDEX_LIKE),
            "table": tbl,
            "rate": rate_info,
            "clock": frame.attrs.get("clock"),
            "iv_method": frame.attrs.get("iv_method"),
            "liquidity_method": liquidity_mod.method(),
            "fetched_at": str(frame["fetched_at"].iloc[0]) if "fetched_at" in frame and len(frame) else None,
            "notes": [
                "The model's chance of finishing in the money is N(d2) under risk-neutral pricing, not a "
                "forecast, and finishing in the money is not the same as a profit: a bought option has to "
                "clear its premium.",
                "Delta is how much the option's price moves for a $1 move in the stock, per share. It "
                "changes as the stock moves (gamma) and is not a probability.",
                "Costs per contract are 100 shares: the ask x 100 is what one contract costs to buy at the "
                "quoted price, before fees.",
            ],
        }

    return await _run(build)


MAX_LEGS = 4


@app.post("/api/options/{ticker}/analyze")
async def options_analyze(ticker: str, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """Payoff, model values, breakevens, max P/L, greeks and scenarios for up
    to four option legs (plus optional stock), priced from the chain. A
    research illustration, not an order (app/analytics/position.py)."""
    sym = ticker.upper().strip()
    raw_legs = payload.get("legs") or []
    if not isinstance(raw_legs, list) or not raw_legs:
        raise HTTPException(status_code=400, detail="Add at least one leg.")
    opt_legs = [l for l in raw_legs if isinstance(l, dict) and l.get("type") in ("call", "put")]
    stock_legs = [l for l in raw_legs if isinstance(l, dict) and l.get("type") == "stock"]
    if len(opt_legs) > MAX_LEGS or len(stock_legs) > 1:
        raise HTTPException(status_code=400, detail="Up to four option legs and one stock leg.")

    def num(v, lo, hi, default):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return default
        return min(max(x, lo), hi)

    slippage = num(payload.get("slippage"), 0.0, 1.0, 0.25)
    fee = num(payload.get("fee_per_contract"), 0.0, 10.0, 0.65)
    days_forward = payload.get("days_forward")
    days_forward = None if days_forward in (None, "") else num(days_forward, 0.0, 3650.0, None)

    def build() -> Dict[str, Any]:
        wanted = sorted({str(l.get("expiry")) for l in opt_legs})
        quote, spot, div, rate_info, frame = _options_frame(sym, wanted or None, max(len(wanted), 1))
        legs: List[Dict[str, Any]] = []
        problems: List[str] = []
        for l in opt_legs:
            side = "short" if l.get("side") == "short" else "long"
            qty = int(num(l.get("qty"), 1, 100, 1))
            try:
                k = float(l.get("strike"))
            except (TypeError, ValueError):
                problems.append("A leg has no strike.")
                continue
            m = frame[(frame["expiry"] == l.get("expiry")) & (frame["strike"] == k)
                      & (frame["is_call"] == (l["type"] == "call"))]
            if m.empty:
                problems.append("No {} {} {} on the chain.".format(l.get("expiry"), k, l["type"]))
                continue
            r = m.iloc[0]
            if r["quote_state"] != "two_sided":
                problems.append("The {} {} {} has no two-sided quote ({}), so it cannot be priced.".format(
                    l.get("expiry"), k, l["type"], str(r["quote_state"]).replace("_", " ")))
                continue
            g = liquidity_mod.grade_row(r.to_dict())
            legs.append({"type": l["type"], "side": side, "qty": qty, "strike": k, "expiry": r["expiry"],
                         "tau": float(r["tau"]), "iv": float(r["iv"]), "mid": float(r["quote_mid"]),
                         "bid": float(r["bid"]), "ask": float(r["ask"]), "contract": r.get("contract"),
                         "liquidity": g, "delta": float(r["delta"])})
        for l in stock_legs:
            legs.append({"type": "stock", "side": "short" if l.get("side") == "short" else "long",
                         "qty": int(num(l.get("qty"), 1, 100000, 100)), "strike": None, "expiry": None,
                         "tau": 0.0, "iv": None, "mid": spot, "bid": spot, "ask": spot})
        seen_contracts: Dict[Any, str] = {}
        for l in legs:
            if l["type"] == "stock":
                continue
            key = (l["expiry"], l["strike"], l["type"])
            if key in seen_contracts and seen_contracts[key] != l["side"]:
                problems.append("The {} {:g} {} is both bought and sold: the two legs cancel. Take one out.".format(
                    l["expiry"], l["strike"], l["type"]))
            seen_contracts.setdefault(key, l["side"])
        if problems:
            raise HTTPException(status_code=422, detail=" ".join(problems))
        out = position_mod.analyse(legs, spot, rate_info["rate"], div, days_forward=days_forward,
                                   slippage=slippage, fee_per_contract=fee,
                                   american=vol_surface_mod.is_american(sym))
        flags: List[str] = []
        today = datetime.now(timezone.utc).astimezone(session_mod.ET).date()
        exd = _ex_dividend(sym)
        # an ex-dividend date already gone is no reason to expect early assignment
        if exd and str(exd)[:10] < today.isoformat():
            exd = None
        first_exp = min((l["expiry"] for l in legs if l["type"] != "stock"), default=None)
        for l in legs:
            if l["type"] == "stock" or l["side"] != "short":
                continue
            itm = (spot > l["strike"]) if l["type"] == "call" else (spot < l["strike"])
            if l["type"] == "call" and itm and exd and exd <= l["expiry"]:
                flags.append("The short {:g} call is in the money with an ex-dividend date ({}) before it "
                             "expires: early assignment is a real possibility the day before.".format(l["strike"], exd))
            if l["type"] == "put" and l["delta"] < -0.8:
                flags.append("The short {:g} put is deep in the money: an American put like this can be "
                             "assigned early.".format(l["strike"]))
            if abs(l["strike"] / spot - 1) < 0.01:
                flags.append("The short {:g} {} is within 1% of the price: if it finishes near the strike, "
                             "whether it is assigned is uncertain until after the close (pin risk).".format(
                                 l["strike"], l["type"]))
        earn = None
        try:
            earn = YF_PROVIDER.earnings_date(sym)
        except Exception:                                         # noqa: BLE001
            earn = None
        out.update({
            "ticker": sym,
            # when the chain these legs were priced from was read: the page says how old the prices are
            "fetched_at": str(frame["fetched_at"].iloc[0]) if "fetched_at" in frame and len(frame) else None,
            "clock": frame.attrs.get("clock"),
            "rate": rate_info,
            "leg_liquidity": [{"strike": l.get("strike"), "type": l["type"], "expiry": l.get("expiry"),
                               **(l.get("liquidity") or {})} for l in legs if l["type"] != "stock"],
            "flags": flags,
            "events": option_contracts_mod.events(first_exp, today, earn, None, exd,
                                           index_like=sym in gex_mod.INDEX_LIKE) if first_exp else [],
            "multi_leg_note": ("The legs' quoted spreads add up to ${:,.2f} for the position. On an exchange's "
                               "complex order book a spread order can fill inside that; nothing here can see "
                               "that book.".format(out["entry"]["legs_full_spread"]))
            if len([l for l in legs if l["type"] != "stock"]) > 1 else None,
        })
        return out

    return await _run(build)


@app.get("/api/macro")
async def macro_panel() -> Dict[str, Any]:
    return await _run(macro_mod.analyse, YF_PROVIDER)


@app.get("/api/sectors")
async def sector_panel() -> Dict[str, Any]:
    return await _run(sectors_mod.analyse, YF_PROVIDER)


@app.get("/api/market")
async def market_panel() -> Dict[str, Any]:
    """Macro + sectors together — one call for the market tab.

    Both always run on yfinance (YF_PROVIDER): the symbol universe here is FX
    pairs, futures, and index tickers that a brokerage options API doesn't
    serve. Run sequentially, not gathered — concurrent yfinance batch
    downloads return partially-empty frames rather than failing loudly.
    """
    def build() -> Dict[str, Any]:
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "macro": macro_mod.analyse(YF_PROVIDER),
            "sectors": sectors_mod.analyse(YF_PROVIDER),
        }

    return await _run(build)


@app.get("/api/longterm/{ticker}")
async def longterm_panel(ticker: str, indices: bool = Query(False)) -> Dict[str, Any]:
    """Long-run analysis of holding the shares themselves.

    Indices live on their own endpoint and their own tab now — a ten-index,
    ten-year pull is slow and has nothing to do with the loaded ticker, so it
    defaults off rather than riding along with every share request.
    """
    # News rides along so the conviction can see a resolved catalyst. Best
    # effort: the long-run read is built from twelve years of prices and must
    # not fail because a headline feed is down. `news_mod.analyse` is cached for
    # ten minutes and the swing tab usually warmed it for the same symbol.
    news_read: Optional[Dict[str, Any]] = None
    try:
        news_read = await _run(news_mod.analyse, YF_PROVIDER, ticker.upper())
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning(
            "longterm: news unavailable for %s: %s", ticker.upper(), exc)

    holding = await _run(longterm.analyse_holding, PROVIDER, ticker.upper(),
                         news_read)
    payload: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "holding": holding,
    }
    # Weekly-horizon version of the same question the swing tab asks: which level
    # has to survive the close. Weekly averages, so the honest cadence note rides
    # along with it.
    payload["close_defence"] = defence_mod.for_longterm(holding)
    if indices:
        payload["indices"] = await _run(longterm.analyse_indices, YF_PROVIDER)
    return payload


@app.post("/api/retirement")
async def retirement_panel(payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Rules-based Roth IRA model allocation, drift and rebalancing plan.

    POST rather than GET because holdings are an arbitrary-length body, and
    because a portfolio shouldn't end up in a URL, a browser history entry or a
    server access log. Nothing here is persisted — the response is computed and
    discarded, and the browser keeps the only copy.

    Horizon, risk, contribution, holdings and stock candidates are all caller
    inputs; the endpoint holds no opinion about the user's situation. Uses
    YF_PROVIDER because the universe is ETFs on a ten-year clock, where
    real-time pricing is irrelevant.
    """
    def build() -> Dict[str, Any]:
        result = retirement_mod.analyse(
            YF_PROVIDER,
            years=int(payload.get("years") or 30),
            risk=str(payload.get("risk") or "balanced"),
            annual_contribution=float(payload.get("annual") or 0),
            holdings=payload.get("holdings"),
            stock_candidates=payload.get("stock_candidates"),
        )
        result["generated_at"] = datetime.now(timezone.utc).isoformat()
        return result

    return await _run(build)


@app.get("/api/indices")
async def indices_panel() -> Dict[str, Any]:
    return await _run(longterm.analyse_indices, YF_PROVIDER)


# Company logos for the search rows and the Dossier header (owner, 2026-10-21: "include the logo as well, make it
# similar to the tradingview screenshots"; on the Dossier header since 2026-10-25, as in Classic). Fetched by Optic, not
# by the reader's browser, so the two logo services never learn which reader looked at which symbol, and kept on disk:
# a logo is asked for once a fortnight, and a symbol with none once
# every two days. Only images are kept; an SVG is served under a sandboxing policy, so one opened on its own cannot
# run anything on Optic's address. A reader's browser draws the symbol's initial when there is no logo.
_LOGO_DIR = os.path.join(os.path.dirname(screen_mod.CACHE_PATH), "logos")
_LOGO_SOURCES = ("https://assets.parqet.com/logos/symbol/{sym}", "https://financialmodelingprep.com/image-stock/{sym}.png")
_LOGO_OK = {"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"}
_LOGO_KEEP, _LOGO_MISS_KEEP, _LOGO_MAX_BYTES = 14 * 86400, 2 * 86400, 200_000
_LOGO_SYM = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")   # fullmatch: listed stocks and funds; indices, futures and pairs have none
_LOGO_LOCK = threading.BoundedSemaphore(4)
# The logo route had the shared thread pool and no bound (SEC-06, BUG-053; Phase 10): any made-up symbol wrote files
# that were never removed and parked a shared worker on two 6-second fetches. Now only listed symbols, on a pool of
# its own, with an hour's budget of outside fetches for the whole server; a refusal over budget is not stored.
_LOGO_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="logo")
_LOGO_FETCHES_PER_HOUR = int(os.environ.get("LOGO_FETCHES_PER_HOUR", "600"))
_logo_fetched: List[float] = []
_logo_budget_lock = threading.Lock()


def _logo_budget() -> bool:
    """Whether one more outside fetch fits in the hour's budget; counts it when it does."""
    now = time.time()
    with _logo_budget_lock:
        _logo_fetched[:] = [t for t in _logo_fetched if now - t < 3600]
        if len(_logo_fetched) >= _LOGO_FETCHES_PER_HOUR:
            return False
        _logo_fetched.append(now)
        return True


def _logo_fetch(sym: str) -> Optional[Tuple[bytes, str]]:
    import urllib.request
    for tpl in _LOGO_SOURCES:
        try:
            req = urllib.request.Request(tpl.format(sym=sym), headers={"User-Agent": "Mozilla/5.0 (Optic Terminal)"})
            with urllib.request.urlopen(req, timeout=6) as r:
                kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                body = r.read(_LOGO_MAX_BYTES + 1)
            if kind in _LOGO_OK and 0 < len(body) <= _LOGO_MAX_BYTES and not body.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
                return body, kind
        except Exception:                                                   # noqa: BLE001
            continue
    return None


# A listed symbol refused for this hour's fetch budget: a miss to say now and forget, since the logo is fetched once the
# budget allows (BUG-184, Phase 11: it went out as a 404 browsers kept for a day)
_LOGO_LATER = "later"


def _logo(sym: str) -> Any:
    """The stored or fetched logo as (bytes, type); None when there is none to be had; `_LOGO_LATER` when the
    budget refused a fetch this hour."""
    os.makedirs(_LOGO_DIR, exist_ok=True)
    base = os.path.join(_LOGO_DIR, sym.replace(".", "_"))
    now = time.time()
    for kind_file in (base + ".type",):
        if os.path.exists(kind_file) and now - os.path.getmtime(kind_file) < _LOGO_KEEP:
            with open(kind_file) as fh:
                kind = fh.read().strip()
            with open(base + ".img", "rb") as fh:
                return fh.read(), kind
    if os.path.exists(base + ".none") and now - os.path.getmtime(base + ".none") < _LOGO_MISS_KEEP:
        return None
    if universe_mod.known_symbol(sym) is False:
        return None
    if not _logo_budget():
        return _LOGO_LATER               # not stored: a listed symbol is fetched once the budget allows
    with _LOGO_LOCK:
        got = _logo_fetch(sym)
    if got is None:
        with open(base + ".none", "w") as fh:
            fh.write("")
        return None
    with open(base + ".img", "wb") as fh:
        fh.write(got[0])
    with open(base + ".type", "w") as fh:
        fh.write(got[1])
    return got


# No logo is 204 No Content: the image's error event still leaves the symbol's initial showing in both apps, and the
# browser logs no "Failed to load resource" for every fund without one in a list of results (BUG-196, Phase 11).
_NO_LOGO_STATUS = 204


@app.get("/api/logo/{symbol}")
async def company_logo(symbol: str) -> Response:
    sym = str(symbol or "").upper()
    if not _LOGO_SYM.fullmatch(sym):      # match() took a trailing newline ("AAPL\n"), a second cache key (SEC-06)
        return Response(status_code=_NO_LOGO_STATUS, headers={"Cache-Control": "public, max-age=86400"})
    got = await asyncio.get_running_loop().run_in_executor(_LOGO_POOL, _logo, sym)
    if got is None:
        return Response(status_code=_NO_LOGO_STATUS, headers={"Cache-Control": "public, max-age=86400"})
    if got == _LOGO_LATER:
        return Response(status_code=_NO_LOGO_STATUS, headers={"Cache-Control": "no-store"})
    body, kind = got
    return Response(content=body, media_type=kind, headers={
        "Cache-Control": "public, max-age=604800",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"})


# Typeahead from one address: a fast typist sends a few a second for a few seconds, and 600 a minute is far above
# that and far below a loop (BUG-053, Phase 10). In memory: a restart costs at most a minute of one caller's burst.
SEARCH_PER_MINUTE = int(os.environ.get("SEARCH_PER_MINUTE", "600"))
_search_calls: Dict[str, List[float]] = {}
_search_lock = threading.Lock()


def _search_allowed(request: Request) -> bool:
    if SEARCH_PER_MINUTE <= 0:
        return True
    who, now = auth_ratelimit.client_ip(request), time.time()
    with _search_lock:
        recent = [t for t in _search_calls.get(who, []) if now - t < 60]
        if len(recent) >= SEARCH_PER_MINUTE:
            _search_calls[who] = recent
            return False
        recent.append(now)
        _search_calls[who] = recent
        if len(_search_calls) > 4096:
            for addr in [a for a, hits in _search_calls.items() if not any(now - t < 60 for t in hits)]:
                _search_calls.pop(addr, None)
    return True


@app.get("/api/search")
async def symbol_search(
    request: Request,
    q: str = Query("", max_length=40, description="Partial symbol or company name"),
    limit: int = Query(10, ge=1, le=25),
) -> Dict[str, Any]:
    """Typeahead for the ticker box. Matches symbol or company name across every
    US-listed symbol, and the indices, rates, currencies and futures Optic quotes,
    ranked so the thing someone meant comes first. `available` is False when the
    symbol directory could not be read, so the box can say so instead of "no match"."""
    if not _search_allowed(request):
        raise HTTPException(status_code=429, detail="That is a lot of searches from this connection in a minute. "
                                                    "Try again in a moment.")
    return await _run(lambda: {"query": q, **universe_mod.search_with_status(q, limit)})


@app.get("/api/symbol-check")
async def symbol_check(request: Request, q: str = Query("", max_length=64),
                       from_: str = Query("", alias="from", max_length=200)) -> Dict[str, Any]:
    """Whether a symbol names something Optic can show a page for (app/symbol_check.py, Handoff 3), asked before a
    Dossier is drawn: listed, an instrument or traded elsewhere opens the page; unknown, no longer trading or not a
    symbol gets the not-found state with the closest listings; "unavailable" says it could not be checked. A miss is
    logged with the attempted text and the page the link was on, sanitised. Limited like the search box."""
    if not _search_allowed(request):
        raise HTTPException(status_code=429, detail="That is a lot of lookups from this connection in a minute. "
                                                    "Try again in a moment.")
    # a listed symbol from the directory in memory, at once; anything else on the check's own threads, so a Dossier's
    # check never queues behind the other pages' data requests (TCEHY timed out behind them, 2026-11-04)
    out = symbol_check_mod.listed_now(q)
    if out is None:
        loop = asyncio.get_running_loop()
        out = await loop.run_in_executor(_SYMBOL_POOL, symbol_check_mod.check, q)
        if out["status"] in symbol_check_mod.REFUSED:
            out["suggestions"] = await loop.run_in_executor(_SYMBOL_POOL, symbol_check_mod.suggestions, q, out.get("symbol"))
            symbol_check_mod.note_miss(out, from_)
    return out


_SYMBOL_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="symbol-check")


# A daily candle's close keeps moving for a few minutes after the bell, while
# the closing auction prints and the feed's daily row settles. A follow-up is
# written once and never corrected, so it does not read a candle until its
# session closed at least this long ago.
SIGNAL_SETTLE_MINUTES = 30


def settled_session(now_et: datetime) -> Optional[str]:
    """The latest session whose close is SIGNAL_SETTLE_MINUTES old, as a date."""
    day = now_et.date()
    for _ in range(10):
        close_at = session_mod.regular_close(day)
        if close_at and close_at + timedelta(minutes=SIGNAL_SETTLE_MINUTES) <= now_et:
            return day.isoformat()
        day -= timedelta(days=1)
    return None


def signal_followup_due(now_et: datetime, last_session: Optional[str]) -> Optional[str]:
    """The session to follow signals up to, or None when that was already done.

    Once per settled session, which is once an evening and not again at the
    weekend, and once after a start (a deploy empties app.state): each event is
    written once, so a repeat costs one download and writes nothing."""
    day = settled_session(now_et)
    return None if day is None or day == last_session else day


def _signal_bars(symbols: List[str]) -> Dict[str, Any]:
    """Settled daily candles for every symbol with a signal to follow up, in
    one download."""
    if not symbols:
        return {}
    frames = YF_PROVIDER.batch_history(sorted(set(symbols)), period="6mo", interval="1d")
    settled = datetime.now(timezone.utc) - timedelta(minutes=SIGNAL_SETTLE_MINUTES)
    out = {}
    for sym, df in (frames or {}).items():
        bars = setups_mod.daily_bars(df, settled)
        if bars is not None:
            out[sym] = bars
    return out


SIGNAL_BASIS = (
    "Each observation is the change in the stock's closing price from the trigger "
    "candle's close to the close a set number of completed candles later. It is "
    "not an options return and not the result of a trade: nothing was bought or "
    "sold, and no option prices are known for those dates. A horizon whose candle "
    "has not printed, or is missing from the feed, is unknown.")


# ------------------------------------------------------------ daily briefing
#
# What changed since yesterday for the reader's names: see app/briefing.py for
# what is compared with what, and why the earnings and filing half needs a
# saved reading from an earlier session.

_BRIEFING_CACHE: Dict[Any, Any] = {}
_BRIEFING_TTL = 600
_BRIEFING_READING: set = set()
_BRIEFING_READING_LOCK = threading.Lock()


def _account_watch_symbols(user_id: str) -> List[str]:
    """Every symbol on this reader's own lists, in list order. Their id in the
    WHERE clause, as every account read is."""
    rows = accounts_db.rows(
        "SELECT i.symbol FROM watchlist_items i JOIN watchlists w ON w.id = i.watchlist_id "
        "WHERE w.user_id = ? ORDER BY w.position, i.position", (user_id,))
    return list(dict.fromkeys(r["symbol"] for r in rows))


def _all_watch_symbols() -> List[str]:
    """For the post-close reading only: which names anyone keeps, the most
    widely kept first, with nothing about who."""
    try:
        return [r["symbol"] for r in accounts_db.rows(
            "SELECT symbol, COUNT(*) AS n FROM watchlist_items GROUP BY symbol "
            "ORDER BY n DESC, symbol")]
    except Exception:                                            # noqa: BLE001
        return []


# A session's readings are taken in batches, one per turn of the tracker loop,
# until every name has one. A name whose reading keeps failing must not keep
# the job busy all night, so a session gets this many batches at most.
BRIEFING_MAX_PASSES = 8


def _briefing_read_soon(symbols: List[str], session: str) -> None:
    """Read the names that have no saved reading yet, off the request. Their
    first comparison is the next session's; this only starts the record."""
    with _BRIEFING_READING_LOCK:
        todo = [s for s in symbols if s not in _BRIEFING_READING]
        _BRIEFING_READING.update(todo)
    if not todo:
        return

    def work() -> None:
        try:
            briefing_mod.capture(YF_PROVIDER, todo, session)
        except Exception as exc:                                  # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("briefing reading failed: %s", exc)
        finally:
            with _BRIEFING_READING_LOCK:
                _BRIEFING_READING.difference_update(todo)

    threading.Thread(target=work, name="briefing-read", daemon=True).start()


def _briefing_report(symbols: List[str], held: List[str]) -> Dict[str, Any]:
    """The briefing for these names: shared and cached by list and session, so
    the Briefing panel and the digests read one computation."""
    now = datetime.now(timezone.utc)
    per = briefing_mod.period(now)
    key = (tuple(symbols), tuple(held), per["latest"])
    hit = _BRIEFING_CACHE.get(key)
    if hit and time.time() - hit[0] < _BRIEFING_TTL:
        return hit[1]
    # The setups scanner's own download: one request for every name, and
    # the same cache entry when the two are asked about the same list.
    frames = _setup_frames(symbols, "SPY") or {}
    bench = frames.get("SPY")

    def bars_for(sym: str):
        return setups_mod.daily_bars(frames.get(sym), now)

    def setups_for(sym: str):
        df = frames.get(sym)
        if df is None or df.empty:
            return None
        try:
            return setups_mod.analyse(sym, df, bench, now=now)
        except Exception as exc:                              # noqa: BLE001
            return {"available": False, "reason": public_errors.public(exc)}

    out = briefing_mod.build(symbols, held, bars_for, setups_for, per)
    # Listed names only: anyone may send sixty well-formed symbols a call, and invented ones took places in the
    # post-close reading order that real names asked about were waiting for (BUG-072, Phase 10)
    briefing_mod.note_requested([s for s in symbols if universe_mod.known_symbol(s) is not False], now)
    out["generated_at"] = now.isoformat()
    if out["unread"]:
        _briefing_read_soon(out["unread"], per["latest"])
    else:
        if len(_BRIEFING_CACHE) > 200:
            _BRIEFING_CACHE.clear()
        _BRIEFING_CACHE[key] = (time.time(), out)
    return out


@app.post("/api/briefing")
async def daily_briefing(request: Request, body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """What changed since yesterday on the reader's watchlist and holdings.

    A POST because a guest's watchlist and holdings live in the browser and
    arrive in the body. A signed-in reader's own lists are added here, read by
    their user id. Stores nothing personal: the names asked about are kept,
    with a time and no owner, so the post-close pass knows what to read."""
    def clean(raw: Any, cap: int) -> List[str]:
        if not isinstance(raw, list):
            return []
        return _setup_symbols(",".join(str(x) for x in raw[:200]), cap)

    held = clean(body.get("holdings"), 40)
    asked = clean(body.get("symbols"), briefing_mod.MAX_SYMBOLS)
    try:
        user = auth_deps.current_user(request)
    except Exception:                                            # noqa: BLE001
        user = None
    own = _account_watch_symbols(user["id"]) if user else []
    symbols = list(dict.fromkeys(held + asked + own))[:briefing_mod.MAX_SYMBOLS]
    if not symbols:
        return {"available": False,
                "reason": "Nothing to compare yet. Add names to your watchlist and this "
                          "compares them session to session."}

    def build() -> Dict[str, Any]:
        out = dict(_briefing_report(symbols, held))
        out["signed_in"] = bool(user)
        return out

    return await _run(build)


# Digests (2026-10-12): the briefing's observed changes, the company's own
# headlines around them labelled as possible explanations, and what is left to
# check. Fixed rules, no model call; shared by every reader of a symbol for the
# session (app/digest.py).
_DIGEST_CACHE: Dict[Any, Any] = {}
_DIGEST_TTL = 900
DIGEST_MAX_SYMBOLS = 15
DIGEST_MAX_NEWS = 8


def _digest_news(symbol: str) -> Dict[str, Any]:
    try:
        return news_mod.analyse(YF_PROVIDER, symbol, 12)
    except Exception as exc:                                      # noqa: BLE001
        return {"articles": [], "error": public_errors.public(exc)}


@app.get("/api/digest/{ticker}")
async def asset_digest(ticker: str) -> Dict[str, Any]:
    syms = _setup_symbols(ticker, 1)
    if not syms:
        raise HTTPException(status_code=400, detail="That does not look like a ticker.")
    sym = syms[0]

    def build() -> Dict[str, Any]:
        per = briefing_mod.period(datetime.now(timezone.utc))
        key = ("one", sym, per["latest"])
        hit = _DIGEST_CACHE.get(key)
        if hit and time.time() - hit[0] < _DIGEST_TTL:
            return hit[1]
        out = digest_mod.compose(sym, _briefing_report([sym], []), _digest_news(sym))
        if len(_DIGEST_CACHE) > 300:
            _DIGEST_CACHE.clear()
        _DIGEST_CACHE[key] = (time.time(), out)
        return out

    return await _run(build)


@app.post("/api/digest")
async def list_digest(body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """A watchlist digest. The names arrive in the body (a guest's list lives in
    the browser); nothing about who asked is kept. Headlines are read only for
    the names that changed, at most DIGEST_MAX_NEWS, to bound the feed calls."""
    raw = body.get("symbols") if isinstance(body.get("symbols"), list) else []
    syms = _setup_symbols(",".join(str(x) for x in raw[:200]), DIGEST_MAX_SYMBOLS)
    if not syms:
        return {"available": False, "reason": "Add names to the watchlist for a digest."}

    def build() -> Dict[str, Any]:
        report = _briefing_report(syms, [])
        changed = [n["symbol"] for n in report.get("names") or [] if n.get("state") == "changed"]
        news = {s: _digest_news(s) for s in changed[:DIGEST_MAX_NEWS]}
        return digest_mod.compose_list(syms, report, news)

    return await _run(build)


VALIDATION_TTL = 6 * 3600
_VALIDATION: Dict[str, Any] = {"at": 0.0, "body": None}


def _setup_observations() -> List[Dict[str, Any]]:
    """Every daily setup trigger's observed closes, once per trigger however
    many readers were alerted to it. No reader's identity leaves this."""
    try:
        got = accounts_db.rows(
            "SELECT s.symbol, s.strategy, s.direction, s.trigger_at, e.label, e.data_as_of, e.change_pct "
            "FROM signals s JOIN signal_events e ON e.signal_id = s.id "
            "WHERE e.kind = 'observation' AND s.timeframe = 'daily' AND e.change_pct IS NOT NULL")
    except Exception:                                             # noqa: BLE001
        return []
    seen, out = set(), []
    for r in got:
        key = (r["symbol"], r["strategy"], r["direction"], r["trigger_at"], r["label"])
        if key in seen:
            continue
        seen.add(key)
        try:
            h = int(str(r["label"]).split()[1])
        except (IndexError, ValueError):
            continue
        out.append({"direction": r["direction"], "horizon": h, "trigger_day": str(r["trigger_at"])[:10],
                    "observed_day": str(r["data_as_of"])[:10], "change_pct": float(r["change_pct"])})
    return out


def _validation_bars(symbols: List[str]) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for sym in symbols:
        try:
            df = PROVIDER.history(sym, period="1y", interval="1d")
        except Exception:                                         # noqa: BLE001
            continue
        if df is not None and not df.empty:
            out[sym] = df
    return out


# What Optic's rules did on history: the historical validation program's
# classification (app/validation/report.py writes it; docs/validation/PROTOCOL.md
# says how). Static between program runs, so read once.
_VALIDATION_HISTORY_PATH = Path(__file__).resolve().parent / "validation" / "history.json"


def _validation_history() -> Optional[Dict[str, Any]]:
    try:
        return json.loads(_VALIDATION_HISTORY_PATH.read_text())
    except (OSError, ValueError):
        return None


@app.get("/api/validation")
async def validation() -> Dict[str, Any]:
    """Whether the composite score, the gamma regime, the walls and the swing
    setups have predicted anything (Options audit O3; app/signal_archive.py).
    Each claim says "collecting" with its counts until it has enough
    observations to test against its baseline. `history` adds what the rules
    that free history can replay did from 1993 to 2026."""
    now = time.time()
    if _VALIDATION["body"] is not None and now - _VALIDATION["at"] < VALIDATION_TTL:
        return _VALIDATION["body"]

    def build() -> Dict[str, Any]:
        return signal_archive.evaluate(signal_archive.reads(), _validation_bars, _setup_observations())

    body = await _run(build)
    body["history"] = _validation_history()
    body["as_of"] = datetime.now(timezone.utc).isoformat()
    _VALIDATION.update(at=now, body=body)
    return body


@app.get("/api/validation/levels")
async def validation_levels(
    request: Request,
    symbol: Optional[str] = Query(None, max_length=12, pattern=r"^[A-Za-z0-9^.\-=]+$"),
    since: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    until: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
) -> Dict[str, Any]:
    """The archive's walls and flip by symbol and day, for the owner: the rows
    `/api/validation` only counts. Asked 2026-10-23 to set Optic's past SPY levels
    beside SpotGamma's for the same days. Owner-only, as the usage page is."""
    _write_guard(request)
    rows = await _run(signal_archive.levels, symbol, since, until)
    return {"rows": rows, "count": len(rows), "rule_version": signal_archive.RULE_VERSION,
            "note": "The first in-session read of each symbol each ET trading day, as the engine reported it; "
                    "a day with no read of the symbol has no row. Walls and flip are from the main read's "
                    "expiries, not the 0 to 5 day read."}


@app.get("/api/signals")
async def signals_list(
    request: Request,
    symbol: Optional[str] = Query(None),
    status: Optional[str] = Query(None, description="unresolved, invalidated or expired"),
    strategy: Optional[str] = Query(None),
    direction: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """The signed-in reader's own signal history, newest trigger first."""
    user = auth_deps.require_user(request)
    sym = (_setup_symbols(symbol or "", 1) or [None])[0] if symbol else None
    rows = await _run(signal_history.history, user["id"], sym, status, strategy, direction)
    return {"signals": rows, "horizons": list(signal_history.HORIZONS),
            "basis": SIGNAL_BASIS, "source": signal_history.SOURCE}


@app.post("/api/signals/followup")
async def signals_followup(body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """What followed a list of signals, for a guest whose history is kept in the
    browser. Stores nothing; reads the same candles the account follow-up does."""
    items = body.get("signals") or []
    if not isinstance(items, list) or len(items) > 60:
        raise HTTPException(status_code=400, detail="Send a list of at most 60 signals.")
    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sym = (_setup_symbols(str(it.get("symbol") or ""), 1) or [None])[0]
        if not sym or it.get("direction") not in ("bull", "bear") or not it.get("trigger_at"):
            continue
        clean.append({"key": str(it.get("signal_key") or "")[:120], "symbol": sym,
                      "direction": it["direction"], "trigger_at": str(it["trigger_at"])[:20],
                      "trigger_price": it.get("trigger_price"), "invalidation": it.get("invalidation"),
                      "params": json.dumps({"signal_ttl": (it.get("params") or {}).get("signal_ttl", 10)})})

    def build() -> Dict[str, Any]:
        bars = _signal_bars([c["symbol"] for c in clean])
        out = {}
        horizons = {}
        for c in clean:
            evs = signal_history.followup_events(
                c, bars.get(c["symbol"]), signal_history._signal_ttl(c))
            out[c["key"]] = evs
            horizons[c["key"]] = signal_history.horizon_states(c, evs)
        return {"events": out, "horizons": horizons,
                "observed_at": datetime.now(timezone.utc).isoformat(), "basis": SIGNAL_BASIS}

    return await _run(build)


# ---------------------------------------------------------------- swing setups
#
# The scanner behind the Swing setups section: explainable entry rules on
# completed candles, for review. See app/analytics/setups.py for the rules and
# what each one may and may not read. Open to guests like every research
# endpoint; it stores nothing.

_SETUP_CACHE: Dict[str, Any] = {}
_SETUP_LOCK = threading.Lock()
SETUP_CACHE_SECONDS = 60
_SETUP_SYMBOL = re.compile(r"^[A-Z0-9.\-^=]{1,12}$")


def _setup_symbols(raw: str, cap: int = 40) -> List[str]:
    out: List[str] = []
    for part in (raw or "").split(","):
        sym = part.strip().upper()
        if sym and _SETUP_SYMBOL.match(sym) and sym not in out:
            out.append(sym)
    return out[:cap]


def _setup_overrides(raw: Optional[str]) -> Dict[str, Any]:
    """The reader's parameters: JSON keyed by preset id, or "*" for every one.

    Unknown presets are dropped here and every value is clamped by the engine,
    so all this has to refuse is what is not a JSON object."""
    if not raw:
        return {}
    if len(raw) > 8000:
        raise HTTPException(status_code=400, detail="The parameters are too long.")
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="The parameters have to be JSON.")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="The parameters have to be a JSON object.")
    out: Dict[str, Any] = {}
    for key, value in data.items():
        if (key == "*" or key in setups_mod.PRESET_BY_ID) and isinstance(value, dict):
            out[key] = {str(k)[:40]: v for k, v in list(value.items())[:80]}
    return out


def _setup_directions(direction: str):
    d = (direction or "both").strip().lower()
    if d == "both":
        return setups_mod.DIRECTIONS
    if d in setups_mod.DIRECTIONS:
        return (d,)
    raise HTTPException(status_code=400, detail="Direction is both, bull or bear.")


def _setup_timeframe(timeframe: str, symbols: List[str]) -> str:
    tf = (timeframe or "daily").strip().lower()
    if tf not in setups_mod.TIMEFRAMES:
        raise HTTPException(status_code=400, detail="Timeframe is daily or 4h.")
    if tf == "4h" and len(symbols) > 1:
        raise HTTPException(
            status_code=400,
            detail="4-hour timing reads one symbol at a time, because each needs its "
                   "own intraday request. Pick one symbol.")
    return tf


def _setup_frames(symbols: List[str], bench: str, period: str = "2y"):
    """One download for every symbol and the benchmark. A scan of forty names
    is one request rather than forty, which is what keeps it inside the feed's
    rate limit."""
    return YF_PROVIDER.batch_history(sorted(set(symbols) | {bench}), period=period, interval="1d")


# What a scan row carries. The rule checks and indicator values are the detail
# view's; carried on every row they made six symbols 359 KB, and forty would
# have been over two megabytes for a table that shows seven columns.
_SETUP_ROW_KEYS = ("symbol", "preset", "label", "family", "kind", "experimental", "direction",
                   "timeframe", "status", "status_at", "armed_at", "trigger", "trigger_level",
                   "invalidation", "explanation", "provisional", "key", "as_of")

# Which states each status filter keeps. "recent" is the default: what is live,
# and what has just ended, since an invalidation is news to somebody who saw it arm.
SETUP_STATUS_FILTERS = {
    "active": ("armed", "triggered"),
    "recent": ("armed", "triggered", "invalidated", "expired"),
    "triggered": ("triggered",),
    "armed": ("armed",),
    "watching": ("watching",),
    "ended": ("invalidated", "expired"),
    "all": setups_mod.STATES,
}


def _setup_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: row.get(k) for k in _SETUP_ROW_KEYS}
    cond = row.get("conditions") or {}
    out["conditions"] = {"met": cond.get("met"), "of": cond.get("of")}
    out["volume_ratio"] = (row.get("volume") or {}).get("ratio")
    return out


def _setup_scan(symbols: List[str], timeframe: str, preset_ids, directions,
                overrides: Dict[str, Any], provisional: bool,
                status: str = "recent") -> Dict[str, Any]:
    keep = SETUP_STATUS_FILTERS.get(status, SETUP_STATUS_FILTERS["recent"])
    bench = setups_mod.benchmark_of(overrides)
    frames = _setup_frames(symbols, bench)
    rows: List[Dict[str, Any]] = []
    failed: List[str] = []
    as_of: Dict[str, str] = {}
    missing: Dict[str, int] = {}
    totals: Dict[str, Dict[str, int]] = {}
    forming = None
    for sym in symbols:
        df = frames.get(sym)
        if df is None or df.empty:
            failed.append(sym)
            continue
        intraday = (YF_PROVIDER.intraday_history(sym, period="1y", interval="4h")
                    if timeframe == "4h" else None)
        try:
            res = setups_mod.analyse(sym, df, frames.get(bench), preset_ids, directions,
                                     overrides, timeframe, intraday, provisional=provisional)
        except Exception as exc:                           # noqa: BLE001
            # One symbol that will not compute must not cost the other thirty-nine.
            logging.getLogger("optic").warning("setups failed for %s: %s", sym, exc)
            failed.append(sym)
            continue
        if not res.get("available"):
            failed.append(sym)
            continue
        counted = {}
        for r in res["rows"]:
            counted[r["status"]] = counted.get(r["status"], 0) + 1
            if r["status"] in keep:
                rows.append(_setup_row(r))
        totals[sym] = counted
        as_of[sym] = res["as_of"]
        forming = forming or res.get("forming")
        if res.get("missing_sessions"):
            missing[sym] = res["missing_sessions"]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "timeframe": timeframe,
        "symbols": symbols,
        "failed": failed,
        "benchmark": bench,
        "benchmark_missing": frames.get(bench) is None,
        "as_of": as_of,
        "forming": forming,
        "missing_sessions": missing,
        "status": status if status in SETUP_STATUS_FILTERS else "recent",
        # Every state counted, filtered or not, so a short table says what it
        # left out rather than looking like a quiet market.
        "counts": totals,
        "rows": rows,
        "method": setups_mod.METHOD,
    }


# ---------------------------------------------------------------- the nightly shortlist (roadmap stage 5)
SHORTLIST_AUTO = os.environ.get("SHORTLIST_AUTO", "true").strip().lower() != "false"
SHORTLIST_POLL_SECONDS = 30 * 60
_SHORTLIST_BUILDING = threading.Lock()


def _shortlist_news(sym: str) -> Dict[str, Any]:
    from . import news as _news
    return _news.analyse(YF_PROVIDER, sym, limit=12)


def _build_shortlist() -> Dict[str, Any]:
    """Build, store and record outcomes; one at a time."""
    if not _SHORTLIST_BUILDING.acquire(blocking=False):
        return shortlist_mod.latest() or {"available": False, "reason": "Being built now."}
    try:
        sl = shortlist_mod.build(YF_PROVIDER, news_for=_shortlist_news)
        shortlist_mod.save(sl)
        shortlist_mod.record_outcomes(YF_PROVIDER)
        return sl
    finally:
        _SHORTLIST_BUILDING.release()


def _last_completed_session() -> Optional[str]:
    now = datetime.now(timezone.utc).astimezone(session_mod.ET)
    d = now.date()
    for _ in range(10):
        close = session_mod.regular_close(d)
        if close and close <= now:
            return d.isoformat()
        d = d - timedelta(days=1)
        now = datetime.combine(d, datetime.max.time(), tzinfo=session_mod.ET)
    return None


async def _shortlist_loop() -> None:
    await asyncio.sleep(120)
    while True:
        try:
            have = shortlist_mod.latest()
            want = _last_completed_session()
            if want and (not have or (have.get("as_of") or "") < want):
                await _run(_build_shortlist)
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("shortlist loop: %s", exc)
        await asyncio.sleep(SHORTLIST_POLL_SECONDS)


@app.get("/api/shortlist")
async def shortlist_view() -> Dict[str, Any]:
    """The latest stored shortlist and the forward record of past ones. Built in the
    background once per completed session; built here only when none is stored yet."""
    def build() -> Dict[str, Any]:
        sl = shortlist_mod.latest() or _build_shortlist()
        return {**sl, "record": shortlist_mod.record_summary(),
                "past": [{"as_of": x["as_of"], "n": len(x.get("items") or []), "version": x.get("version")}
                         for x in shortlist_mod.history(20)]}
    return await _run(build)


@app.get("/api/setups/catalogue")
async def setups_catalogue() -> Dict[str, Any]:
    """Every preset, its rules for both directions, and its parameters."""
    return setups_mod.catalogue()


@app.get("/api/setups")
async def setups_scan(
    symbols: str = Query("", description="Comma-separated symbols, at most 40"),
    timeframe: str = Query("daily", description="daily, or 4h for one symbol"),
    presets: str = Query("", description="Comma-separated preset ids; blank is all"),
    direction: str = Query("both", description="both, bull or bear"),
    params: Optional[str] = Query(None, description="JSON keyed by preset id, or * for all"),
    provisional: bool = Query(False, description="Also read the forming candle, marked provisional"),
    status: str = Query("recent", description="active, recent, triggered, armed, watching, ended or all"),
) -> Dict[str, Any]:
    """Swing setups across a list of symbols, on completed candles.

    Cached for a minute per request: the Options tab redraws every twenty
    seconds during the session, and a completed candle does not change between
    redraws."""
    wanted = _setup_symbols(symbols)
    if not wanted:
        raise HTTPException(status_code=400, detail="Name at least one symbol.")
    tf = _setup_timeframe(timeframe, wanted)
    preset_ids = [p for p in (presets or "").split(",") if p in setups_mod.PRESET_BY_ID] or None
    dirs = _setup_directions(direction)
    overrides = _setup_overrides(params)
    status = (status or "recent").strip().lower()
    if status not in SETUP_STATUS_FILTERS:
        raise HTTPException(status_code=400, detail="Unknown status filter.")
    key = json.dumps([wanted, tf, preset_ids, list(dirs), overrides, bool(provisional), status,
                      int(time.time() // SETUP_CACHE_SECONDS)], sort_keys=True, default=str)
    with _SETUP_LOCK:
        hit = _SETUP_CACHE.get(key)
    if hit is not None:
        return hit
    out = await _run(_setup_scan, wanted, tf, preset_ids, dirs, overrides, bool(provisional), status)
    with _SETUP_LOCK:
        if len(_SETUP_CACHE) > 64:
            _SETUP_CACHE.clear()
        _SETUP_CACHE[key] = out
    return out


@app.get("/api/setups/{ticker}/detail")
async def setups_detail(
    ticker: str,
    preset: str = Query(...),
    direction: str = Query("bull"),
    timeframe: str = Query("daily"),
    params: Optional[str] = Query(None),
    slippage_bps: float = Query(5.0, ge=0, le=200),
    target_r: float = Query(2.0, ge=0.5, le=10),
    max_hold: int = Query(20, ge=1, le=120),
) -> Dict[str, Any]:
    """One setup in full: its row, the chart with its anchors and trigger, and
    how its triggers played out on this stock's past daily candles.

    The row and chart come from the same two years of candles the scan reads,
    so the two cannot disagree. The historical evaluation reads five years, to
    give it more trades to count, and says how many it found."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That is not a symbol.")
    if preset not in setups_mod.PRESET_BY_ID:
        raise HTTPException(status_code=400, detail="Unknown setup.")
    dirs = _setup_directions(direction)
    if len(dirs) != 1:
        raise HTTPException(status_code=400, detail="Direction is bull or bear.")
    tf = _setup_timeframe(timeframe, [sym])
    overrides = _setup_overrides(params)
    opts = {"slippage_bps": slippage_bps, "target_r": target_r, "max_hold": max_hold}

    def build() -> Dict[str, Any]:
        bench = setups_mod.benchmark_of(overrides)
        frames = _setup_frames([sym], bench)
        if frames.get(sym) is None:
            raise HTTPException(status_code=404, detail="No price history for {}.".format(sym))
        intraday = (YF_PROVIDER.intraday_history(sym, period="1y", interval="4h")
                    if tf == "4h" else None)
        res = setups_mod.analyse(sym, frames.get(sym), frames.get(bench), [preset], dirs,
                                 overrides, tf, intraday, provisional=True,
                                 detail=(preset, dirs[0]))
        if not res.get("available"):
            raise HTTPException(status_code=404, detail=res.get("reason") or "No candles.")
        out = {"row": res["rows"][0], **res.get("detail", {}), "forming": res.get("forming"),
               "benchmark": res.get("benchmark"), "method": setups_mod.METHOD}
        if tf == "daily":
            long_frames = _setup_frames([sym], bench, period="5y")
            past = setups_mod.analyse(sym, long_frames.get(sym), long_frames.get(bench),
                                      [preset], dirs, overrides, "daily",
                                      detail=(preset, dirs[0]), history_opts=opts)
            out["history"] = (past.get("detail") or {}).get("history") or {
                "available": False, "reason": "No longer history could be read."}
        else:
            out["history"] = {"available": False,
                              "reason": "Historical evaluation is on daily candles only."}
        return out

    return await _run(build)


@app.get("/api/setups/{ticker}/options")
async def setups_options(
    ticker: str,
    direction: str = Query("bull"),
    dte_min: int = Query(21, ge=0, le=730),
    dte_max: int = Query(60, ge=1, le=730),
    min_oi: int = Query(100, ge=0),
    min_volume: int = Query(10, ge=0),
    max_spread_pct: float = Query(10.0, ge=0.5, le=100),
    delta_min: float = Query(0.2, ge=0, le=1),
    delta_max: float = Query(0.8, ge=0, le=1),
    hold_days: int = Query(30, ge=1, le=365),
    budget: Optional[float] = Query(None, ge=0, le=1_000_000),
) -> Dict[str, Any]:
    """Contracts for a setup's direction, assessed apart from the setup.

    The signal comes from the stock. This lists the contracts on that side that
    pass the reader's filters, with the counts each filter removed, and does not
    rank them."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That is not a symbol.")
    dirs = _setup_directions(direction)
    if len(dirs) != 1:
        raise HTTPException(status_code=400, detail="Direction is bull or bear.")
    filters = {"dte_min": dte_min, "dte_max": max(dte_min, dte_max), "min_oi": min_oi,
               "min_volume": min_volume, "max_spread_pct": max_spread_pct,
               "delta_min": min(delta_min, delta_max), "delta_max": max(delta_min, delta_max),
               "hold_days": hold_days, "budget": budget if budget and budget > 0 else None}

    def build() -> Dict[str, Any]:
        quote = PROVIDER.quote(sym) or {}
        spot = quote.get("price")
        chain = PROVIDER.options_chain(sym, max_expiries=6)
        frame = None
        if chain is not None and not chain.empty and spot:
            frame = gex_mod.compute_exposure(chain, spot, rate=_rate(),
                                             div=quote.get("dividend_yield") or 0.0)
        try:
            earnings = YF_PROVIDER.earnings_date(sym)
        except Exception:                                  # noqa: BLE001
            earnings = None
        out = setups_mod.contracts_for(frame, spot, dirs[0] == "bull", filters, earnings)
        out["symbol"] = sym
        out["spot"] = spot
        # The same test /api/health uses: Tradier's chain is live when it is
        # configured, and the free feed's is delayed.
        out["realtime"] = _realtime_chain()
        if not out["realtime"]:
            out["notes"] = out["notes"] + [delays_mod.chain_sentence()]
        return out

    return await _run(build)


@app.get("/api/watches/catalogue")
async def watch_catalogue() -> Dict[str, Any]:
    """The conditions a watch can be built from, and what each one reads."""
    return watches_mod.catalogue()


# Each check builds a full swing snapshot, about 20 seconds of fetching, for anyone (BUG-072, Phase 10). The Alerts
# page checks one symbol at a time, a reader's whole list in a minute or two; 60 in ten minutes is well above that.
WATCH_CHECKS_PER_10_MIN = int(os.environ.get("WATCH_CHECKS_PER_10_MIN", "60"))
_watch_checks: Dict[str, List[float]] = {}
_watch_checks_lock = threading.Lock()


def _watch_check_allowed(request: Request) -> bool:
    if WATCH_CHECKS_PER_10_MIN <= 0 or _is_owner(request):
        return True
    who, now = auth_ratelimit.client_ip(request), time.time()
    with _watch_checks_lock:
        recent = [t for t in _watch_checks.get(who, []) if now - t < 600]
        if len(recent) >= WATCH_CHECKS_PER_10_MIN:
            _watch_checks[who] = recent
            return False
        recent.append(now)
        _watch_checks[who] = recent
        if len(_watch_checks) > 4096:
            for addr in [a for a, hits in _watch_checks.items() if not any(now - t < 600 for t in hits)]:
                _watch_checks.pop(addr, None)
    return True


@app.post("/api/watches/check")
async def watch_check(request: Request, body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Evaluate a set of watches and report which have tripped.

    A POST because the client sends its watch definitions in the body — there
    is no sign-in, so there is no server-side row to look them up from, and a
    query string long enough to hold ten conditions is not a URL.

    Deliberately NOT behind the write guard: it stores nothing. It reads the
    same panels the analysis page reads and returns a verdict per watch, so it
    is a read that happens to need a body.

    One symbol per request. The alternative is a loop over `_swing_snapshot`,
    which is ~20 seconds each — the client checks the symbols it cares about
    and stops when it has what it needs.
    """
    ticker = str(body.get("ticker") or "").upper().strip()
    rows = body.get("watches") or []
    # Only to know whose signal history a firing alert belongs in. The check
    # itself needs no account, so an accounts database that cannot answer
    # makes this a guest's check, not a failed one.
    try:
        user = auth_deps.current_user(request)
    except Exception as exc:  # noqa: BLE001 - see above
        logging.getLogger("uvicorn.error").warning("watch check: account lookup failed: %s", exc)
        user = None
    if not ticker:
        raise HTTPException(status_code=400, detail="A ticker is required.")
    if not isinstance(rows, list) or len(rows) > 25:
        raise HTTPException(status_code=400,
                            detail="Send a list of at most 25 watches.")
    if not _watch_check_allowed(request):
        raise HTTPException(status_code=429, detail="That is a lot of alert checks from this connection in ten "
                                                    "minutes. The scheduled check still runs; try again shortly.")

    def build() -> Dict[str, Any]:
        payload = _swing_snapshot(ticker, None, 1, False, include_earnings=True)
        try:
            payload["next_earnings_date"] = YF_PROVIDER.earnings_date(ticker)
        except Exception:
            payload["next_earnings_date"] = None
        if any(isinstance(r, dict) and r.get("kind") == "swing_setup" for r in rows):
            _attach_setups(payload, ticker)
        results = watches_mod.check(payload, rows)
        # A signed-in reader's swing-setup alert that this check found firing
        # goes into their signal history now, as the scheduled runner would
        # have it. A guest's is kept by the page, in this browser.
        for res in results:
            if res.get("met") and res.get("kind") == "swing_setup":
                if user:
                    watch_runner.record_signal(user["id"], res, "alert check on the page")
                # The same record, for a guest's browser to keep: built here, by
                # the one function the account path uses, so the two cannot
                # describe one trigger differently.
                res["signal_record"] = watch_runner.signal_record(res)
        return {
            "ticker": ticker,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "results": results,
            "met": [r for r in results if r.get("met")],
            "price": (payload.get("quote") or {}).get("price"),
        }

    return await _run(build)


def _watch_snapshot(symbol: str) -> Dict[str, Any]:
    """The payload `watches.check` reads, for one symbol.

    Module-level rather than a closure inside the endpoint, because the
    scheduled loop needs the same thing and two copies of "how to build a
    snapshot for a watch" is how the endpoint and the schedule come to evaluate
    different conditions from the same stored row.
    """
    payload = _swing_snapshot(symbol, None, 1, False, include_earnings=True)
    try:
        payload["next_earnings_date"] = YF_PROVIDER.earnings_date(symbol)
    except Exception:
        # An earnings date that will not load costs the earnings_near condition
        # and nothing else. Every other watch on this symbol still evaluates.
        payload["next_earnings_date"] = None
    _attach_setups(payload, symbol)
    return payload


def _attach_setups(payload: Dict[str, Any], symbol: str) -> None:
    """The Swing setups rows a `swing_setup` watch reads.

    Every preset with its default settings, on completed daily candles. From the
    provider's cached history: the snapshot above has just read this symbol's,
    and the benchmark's is shared by every symbol in a pass. A failure costs the
    setup watches and nothing else."""
    try:
        bench = "SPY"
        payload["setups"] = setups_mod.analyse(
            symbol, YF_PROVIDER.history(symbol, period="2y", interval="1d"),
            YF_PROVIDER.history(bench, period="2y", interval="1d"))
    except Exception as exc:                               # noqa: BLE001
        logging.getLogger("optic").info("setups for %s skipped: %s", symbol, exc)
        payload["setups"] = {"available": False, "rows": [], "reason": public_errors.public(exc, 300)}


@app.post("/api/watches/run")
async def watches_run(request: Request) -> Dict[str, Any]:
    """Evaluate every stored watch and record what fired.

    Behind the write guard because it writes, and because it is the expensive
    end of the app: one snapshot per distinct symbol under watch. Meant for the
    scheduler, and usable by hand from the same place the scans are triggered.

    The snapshot function is handed in rather than imported by the runner, so
    the runner has no dependency on this module and a test can drive it with no
    network at all.
    """
    _write_guard(request)

    def build() -> Dict[str, Any]:
        return watch_runner.run_once(_watch_snapshot)

    return await _run(build)


@app.get("/api/contracts")
async def federal_contracts(
    ticker: Optional[str] = Query(None, max_length=10,
                                  description="Resolve this symbol to a contractor"),
    limit: int = Query(12, ge=1, le=50),
) -> Dict[str, Any]:
    """Federal contract awards from USAspending.

    With no ticker: the largest new awards market-wide, which is the access
    pattern that API serves well and the useful default -- most federal
    contractors are private, so a view that only worked for a matched symbol
    would be blank most of the time.

    With one: that company's awards, but only when the recipient can be
    matched exactly. app/contracts.py explains why the rule is equality and
    not a keyword search; the short version is that asking USAspending for
    "Apple" returns a company that presses apples.

    The symbol is resolved to a legal name through the local universe file
    rather than the provider: it is a dictionary lookup against a list this
    app already keeps, where a quote would be a network call to learn a name
    that does not change.
    """
    def build() -> Dict[str, Any]:
        sym = (ticker or "").upper().strip()
        if not sym:
            return contracts_mod.recent(limit=limit)
        hits = universe_mod.search(sym, 5)
        exact = next((h for h in hits if (h.get("symbol") or "").upper() == sym), None)
        if not exact:
            return {"available": True, "matched": False, "scope": "company",
                    "ticker": sym, "awards": [],
                    "reason": "No US-listed company with that symbol.",
                    "source": "https://www.usaspending.gov/"}
        return contracts_mod.for_company(exact.get("name") or sym, sym, limit=limit)

    return await _run(build)


@app.post("/api/paper/mark")
async def paper_book_mark(payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Mark a hand-entered paper book. Nothing is stored.

    POST rather than GET for the reason `/api/retirement` is: a book is an
    arbitrary-length body, and somebody's positions should not end up in a URL,
    a browser history entry or a server access log. The response is computed
    and discarded; the browser keeps the only copy.

    Stored nowhere on purpose, not by omission. This terminal has no sign-in,
    so a server-side book would be one book shared by every visitor. See
    app/papertrade.py, which also explains why this cannot write to the ledger
    behind Optic Portfolio: a track record a reader can edit is not one.
    """
    def build() -> Dict[str, Any]:
        out = papertrade_mod.mark_book(
            YF_PROVIDER, payload.get("positions") or [], rate=_rate())
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out

    return await _run(build)


@app.get("/api/watchlist")
async def watchlist_feed(
    symbols: str = Query("", description="Comma-separated symbols"),
) -> Dict[str, Any]:
    """The watchlist as a feed: price, change, what changed, and a signal.

    The list itself lives in the browser. There is no sign-in — anyone can use
    this terminal — so there is no user to hang a server-side watchlist on, and
    localStorage is the honest place for it. The client sends what it has and
    this endpoint enriches it.

    Capped at 40 symbols. One batched history pull is fast, but the cap stops a
    hand-crafted query from turning this into a market-wide download.
    """
    wanted = [s.strip().upper() for s in symbols.split(",") if s.strip()][:40]
    return await _run(watchlist_mod.build, YF_PROVIDER, wanted)


@app.get("/api/watchlist/earnings")
async def watchlist_earnings(
    symbols: str = Query("", description="Comma-separated symbols"),
) -> Dict[str, Any]:
    """The next earnings date for each name on a list, asked after the rows have painted.
    One provider call per company, cached for an hour, so it is capped at 40 like the feed."""
    wanted = [s.strip().upper() for s in symbols.split(",") if s.strip()][:40]
    return await _run(watchlist_mod.earnings_dates, YF_PROVIDER, wanted)


@app.get("/api/home")
async def home_summary() -> Dict[str, Any]:
    """Everything the landing page needs, in one request.

    The home page was making zero calls and showing a marketing page. It now
    opens with the market's actual state, and four requests to paint one screen
    would make the first thing a reader sees the slowest — so the index board,
    the macro instruments, the day's read and the alert list are assembled here.

    Every leg is best-effort and reports its own absence. A landing page that
    500s because one feed is down is worse than one that says which panel is
    missing.
    """
    def build() -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "degraded": [],
        }

        def leg(name: str, fn):
            try:
                out[name] = fn()
            except Exception as exc:
                logging.getLogger("uvicorn.error").warning(
                    "home leg %s unavailable: %s", name, exc)
                out[name] = None
                out["degraded"].append(name)

        # The same board the Indices tab draws, and the same macro read the
        # Market tab draws. Reused rather than reimplemented so the landing page
        # cannot disagree with the page it links to.
        leg("indices", lambda: sector_board_mod.build(
            YF_PROVIDER, sector_board_mod.INDEX_ETFS))
        leg("macro", lambda: macro_mod.analyse(YF_PROVIDER))
        leg("session", session_mod.state)
        leg("alerts", lambda: alerts_mod.recent(limit=4))
        # The day's read is already written and cached daily, so this costs a
        # dictionary lookup rather than a model call.
        leg("read", _home_read)
        # The desk is assembled from legs already fetched above, so it adds one
        # small quote and one FRED series rather than another pass over the
        # market. Placed last because it reads `out["macro"]`.
        leg("morning_desk", lambda: _morning_desk(out.get("macro")))
        _note_thin_legs(out)
        return out

    return await _run(build)


def _note_thin_legs(out: Dict[str, Any]) -> None:
    """An answer that came back empty, or short of prices, is as missing as
    one that raised. Only a raise was counted, so a throttled feed that
    returned a board with no rows made the page look healthy and quietly drop
    cells (/api/home's `degraded`, read by the Home page's footnote)."""
    board = out.get("indices")
    if board is not None:
        rows = board.get("rows") or []
        bare = [str(r.get("symbol")) for r in rows if r.get("price") is None]
        if not rows or board.get("available") is False:
            out["degraded"].append("indices")
        elif bare:
            out["degraded"].append("indices ({} without a price)".format(", ".join(bare)))
    macro = out.get("macro")
    if macro is not None:
        found = macro.get("instruments") or {}
        bare = [k for k, v in found.items() if (v or {}).get("last") is None]
        if not found:
            out["degraded"].append("macro")
        elif bare:
            out["degraded"].append("macro ({} of {} instruments without a price)".format(
                len(bare), len(found)))


# Today's desk prose, written once and shared. Keyed on the desk's date, which
# is what makes an AI-written note affordable at all: the home page is the most
# requested endpoint in the app, and a call per view would be a call per reader.
#
# Kept on disk as well (`app/ai_store.py`). This dict was the only copy, and
# Railway starts a new process on every deploy, so a day of twenty deploys paid
# for twenty desks.
_DESK_PROSE: Dict[str, Any] = {}
# A desk that fails to write is tried once more an hour later, and that is all
# for the day. The failure used to be held until midnight, but by the process
# alone, so every deploy tried again. The attempts are claimed on disk in one
# statement (`ai_store.claim`), which is also what stops two readers arriving
# together on a new day from each paying for the same desk.
DESK_MAX_ATTEMPTS = 2
DESK_RETRY_SECONDS = 3600.0


def _desk_prose(desk: Dict[str, Any], write: bool = False) -> Optional[Dict[str, Any]]:
    """The written voice for today, or None to keep the deterministic one.

    Cached on the date and nothing else. A failure is held by its attempts,
    counted on disk, so an unavailable model at 9am is not retried on every
    request for the rest of the day, or on every deploy. `None` is a legitimate
    answer here rather than an error, because `morning_desk.build` has already
    written a correct note.

    `write` is the keep-warm job's alone. A reader's request only reads what is kept: a reader opening Home made the
    first write of the day and up to twelve rewrites, a paid call on a page load (BUG-032, Phase 10; the owner's rule
    that reading a page costs nothing).
    """
    day = desk.get("date")
    if not day:
        return None
    if _DESK_PROSE.get(day) is not None:
        return _DESK_PROSE[day]
    stored = ai_store.kept("desk", day)
    if stored:
        prose = stored[0]
    elif not write:
        return None
    elif ai_store.claim("desk", day, DESK_MAX_ATTEMPTS, DESK_RETRY_SECONDS):
        prose = _write_desk_prose(desk, day)
    else:
        # Being written for another request, or failed within the hour, or
        # twice today: the assembled desk, without paying or waiting.
        prose = None
    # One day at a time. Yesterday's note is of no use to anyone and holding it
    # would grow this dict for the life of the process.
    _DESK_PROSE.clear()
    _DESK_PROSE[day] = prose
    return prose


def _write_desk_prose(desk: Dict[str, Any], day: str) -> Optional[Dict[str, Any]]:
    """One attempt at the desk's prose, already claimed, kept when it is written."""
    try:
        prose = ai.write_morning_desk(desk)
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning(
            "morning desk prose unavailable: %s", exc)
        prose = None
    if prose:
        # What it was written against, so a later request can tell whether it
        # still describes the tape (see _desk_moved).
        prose["tape_marks"] = _desk_tape(desk)
        prose["written_at"] = datetime.now(timezone.utc).isoformat()
        ai_store.keep("desk", day, prose)
    return prose


# A written desk the tape has moved past is written again: "just have it update
# whenever necessary". Necessary is the same test that hides it (_desk_moved),
# so a rewrite happens exactly when the written one stops matching the figures.
# On a reader's request, so a quiet night costs nothing, and in the background,
# so that reader is shown the assembled desk rather than kept waiting. At most
# one rewrite each DESK_REWRITE_SECONDS, and DESK_REWRITES_PER_DAY in a day,
# both counted on disk so a deploy or a second process cannot add to them: a
# choppy tape crosses the line every few minutes, and each rewrite is a paid
# call of about six cents.
DESK_REWRITE_SECONDS = float(os.environ.get("DESK_REWRITE_MINUTES", "30")) * 60
DESK_REWRITES_PER_DAY = int(os.environ.get("DESK_REWRITES_PER_DAY", "12"))


def _rewrite_desk_soon(desk: Dict[str, Any]) -> bool:
    """Start writing the desk again, unless one was started too recently or the
    day's are used up. True when one was started."""
    day = desk.get("date")
    if not day or ai.available().get("enabled") is not True:
        return False
    slot = int(time.time() // DESK_REWRITE_SECONDS)
    if not ai_store.claim("desk-rewrite", "{}:{}".format(day, slot), 1, 0.0):
        return False
    if not ai_store.claim("desk-rewrites", day, DESK_REWRITES_PER_DAY, 0.0):
        return False
    threading.Thread(target=_rewrite_desk, args=(desk, day), name="desk-rewrite",
                     daemon=True).start()
    return True


def _rewrite_desk(desk: Dict[str, Any], day: str) -> None:
    """One rewrite. The written desk it replaces stays until this one is kept."""
    try:
        prose = ai.write_morning_desk(desk)
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning("morning desk rewrite failed: %s", exc)
        return
    if not prose:
        return
    prose["tape_marks"] = _desk_tape(desk)
    prose["written_at"] = datetime.now(timezone.utc).isoformat()
    ai_store.keep("desk", day, prose)
    # Into memory too, unless the date has moved on while this was writing.
    if day in _DESK_PROSE or not _DESK_PROSE:
        _DESK_PROSE.clear()
        _DESK_PROSE[day] = prose


# How far the tape may move before the written desk stops describing it.
#
# The written voice is written once a day and was served until midnight, so
# the figures in its lead froze at whatever the first reader of the day saw:
# a note that said futures were down slightly at 9am still said so after a
# rally. Past these limits the deterministic desk is shown instead. It is
# built on every request anyway, so being accurate costs nothing. A tenth of
# a point is where a printed two-decimal change stops being a rounding matter,
# and a change of the lead's own word ("up slightly" to "flat") is stale
# whatever the size.
DESK_STALE_PCT = 0.1
DESK_STALE_VIX = 0.5


def _desk_tape(desk: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """The figures the lead quotes: each index future's day change, and the VIX."""
    tape = desk.get("tape") or {}
    marks: Dict[str, Optional[float]] = {
        r["symbol"]: r.get("chg_1d") for r in (tape.get("futures") or []) if r.get("symbol")}
    marks["^VIX"] = (tape.get("vix") or {}).get("last")
    return marks


def _desk_moved(then: Dict[str, Optional[float]], now: Dict[str, Optional[float]]) -> bool:
    for sym, was in then.items():
        cur = now.get(sym)
        if was is None or cur is None:
            if was is not cur:
                return True             # a figure appeared or vanished
            continue
        if sym == "^VIX":
            if abs(cur - was) > DESK_STALE_VIX:
                return True
        elif (abs(cur - was) > DESK_STALE_PCT
              or morning_desk_mod._move_word(cur) != morning_desk_mod._move_word(was)):
            return True
    return False


def _rate_path_for(events_out: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What fed funds futures price for the next decision, by the arithmetic in
    `morning_desk.rate_path`. Shared by the Desk card and the daily edition so
    the two cannot disagree."""
    try:
        quotes = YF_PROVIDER.batch_quote([morning_desk_mod.RATE_SYMBOL])
        month = YF_PROVIDER.contract_month(morning_desk_mod.RATE_SYMBOL)
        dff = econ_mod.series("DFF", years=1)
        effective = ((dff or {}).get("latest") or {}).get("value")
        meeting = None
        for row in ((events_out or {}).get("events") or []):
            title = (row.get("title") or "").lower()
            # The decision, not its minutes three weeks later: both say FOMC.
            if ("fomc" in title or "federal open market" in title) and "minutes" not in title:
                meeting = row.get("at")
                break
        return morning_desk_mod.rate_path(
            quotes.get(morning_desk_mod.RATE_SYMBOL), effective, month, meeting)
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning(
            "morning desk: rate path unavailable: %s", exc)
        return {"available": False, "reason": "The rate path could not be built."}


def _desk_index_surface(sym: str) -> Optional[Dict[str, Any]]:
    """An index ETF's corrected options surface for the daily edition: the
    nearest expiry a day or more out, the one nearest a week and the one nearest
    a month, on the same clock, quotes and IV solve as the Options tab."""
    listed = _listed_expiries(sym) or []
    pick: List[str] = []
    for target in (1, 7, 30):
        cands = [e for e in listed if vol_surface_mod.expiry_dte(e) >= 1 and e not in pick]
        if cands:
            pick.append(min(cands, key=lambda e: abs(vol_surface_mod.expiry_dte(e) - target)))
    if not pick:
        return {"available": False, "reason": "no listed expiries"}
    quote = PROVIDER.quote(sym) or {}
    spot = quote.get("price")
    chain = PROVIDER.options_chain(sym, expiries=sorted(pick), max_expiries=len(pick))
    unusable = _chain_unusable(chain, spot)
    if chain is None or chain.empty or unusable or not spot:
        return {"available": False, "reason": unusable or "no chain"}
    rate = _rate()
    div = quote.get("dividend_yield") or 0.0
    chain = vol_surface_mod.apply_clock(chain)
    chain = vol_surface_mod.apply_quotes(chain)
    chain = vol_surface_mod.resolve_surface(chain, spot, rate, div,
                                            american=vol_surface_mod.is_american(sym))
    return vol_surface_mod.build(chain, spot, rate, div)


def _desk_sources() -> "desk_edition_mod.Sources":
    from .analytics.sectors import SECTORS, THEMES

    def wires() -> List[Dict[str, Any]]:
        return feeds_mod.load_kind("wire")[0]

    def official() -> List[Dict[str, Any]]:
        return feeds_mod.load_kind("macro")[0]

    return desk_edition_mod.Sources(
        provider=YF_PROVIDER,
        macro=lambda: macro_mod.analyse(YF_PROVIDER),
        fred_series=lambda code: econ_mod.series(code, years=2),
        events=lambda: events_mod.upcoming(earlier_today=True),
        earnings_week=lambda: earnings_week_mod.build(YF_PROVIDER, offset=0),
        wires=wires, official=official,
        rate_path=_rate_path_for,
        index_surface=_desk_index_surface,
        quotes=lambda syms: YF_PROVIDER.batch_quote(syms),
        session_mod=session_mod, sectors=SECTORS, themes=THEMES,
        dispersion=lambda: dispersion_mod.build(YF_PROVIDER),
        index_gex=lambda sym: (_swing_snapshot(sym, None, 4, False, include_earnings=False,
                                               include_company=False) or {}).get("gex") or {})


def _morning_desk(macro: Optional[Dict[str, Any]], write: bool = False) -> Dict[str, Any]:
    """Today's desk, from panels already built plus the rate path.

    The macro strip is passed in rather than refetched: the desk quotes the same
    figures the strip above it shows, and two fetches would let them disagree.

    Every input is optional. A desk with no calendar still has a tape, and one
    with no rate quote still has a calendar, so each leg fails to None rather
    than failing the panel.
    """
    events_out = None
    try:
        events_out = events_mod.upcoming()
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning(
            "morning desk: calendar unavailable: %s", exc)

    rate = _rate_path_for(events_out)

    stories = None
    try:
        read = _home_read()
        stories = (read or {}).get("stories")
    except Exception:                                           # noqa: BLE001
        stories = None

    # The desk's date is New York's. `build` defaulted to date.today(), the
    # server's own date, which on a UTC host turns over at 8pm Eastern and
    # filed the evening's desk under tomorrow.
    desk = morning_desk_mod.build(macro=macro, events=events_out, rate=rate,
                                  stories=stories,
                                  today=datetime.now(timezone.utc).astimezone(session_mod.ET).date())

    # The prose is an overlay, never a replacement. Every figure in `desk` stays
    # exactly as assembled, so the note and the strip above it cannot disagree,
    # and a section the model declines to write keeps the deterministic one.
    desk["voice"] = "mechanical"
    prose = _desk_prose(desk, write=write)
    # Why the written voice is not the one showing, for the line under the desk.
    # It said "not configured on this deployment" for every case, which was
    # untrue on the live site the day its note failed to write.
    if prose and _desk_moved(prose.get("tape_marks") or {}, _desk_tape(desk)):
        desk["voice_reason"] = "moved"
        desk["written_at"] = prose.get("written_at")
        # And written again, against the tape as it is now, so the written
        # voice comes back describing it (see _rewrite_desk_soon): by the keep-warm job, never a reader (BUG-032).
        desk["rewriting"] = _rewrite_desk_soon(desk) if write else False
        prose = None
    elif not prose:
        # Since only the keep-warm job writes it (BUG-032), "not written" is often "not tried yet today" or "switched
        # off", which Home called "could not be produced" (BUG-186, Phase 11)
        if ai.available().get("enabled") is not True:
            desk["voice_reason"] = "unconfigured"
        elif not DESK_PROSE_AUTO:
            desk["voice_reason"] = "off"
        elif not ai_store.attempts("desk", str(desk.get("date") or "")):
            desk["voice_reason"] = "pending"
        else:
            desk["voice_reason"] = "unwritten"
    if prose:
        desk["voice"] = "written"
        desk["written_by"] = prose.get("written_by")
        # when these words were written, for the footer: /api/home's own time is when the page was assembled,
        # which can be hours after the note (post-demo Phase 04, registry B H-2)
        desk["written_at"] = prose.get("written_at")
        desk["lead"] = prose["lead"]
        for key in ("scenarios", "note", "overall"):
            if prose.get(key):
                desk[key] = prose[key]
    # The daily edition's headline and summary, when one is kept: the card
    # leads with it and links to the whole edition on the Read page. Read from
    # the store only; the home page never writes an edition.
    try:
        served = desk_edition_mod.served(datetime.now(timezone.utc), session_mod)
        if served.get("available"):
            ed = served["edition"]
            desk["edition"] = {"key": ed.get("key"), "date": ed.get("date"), "slot": ed.get("slot"),
                               "slot_label": ed.get("slot_label"), "headline": ed.get("headline"),
                               "summary": (ed.get("summary") or {}).get("text"), "is_today": served.get("is_today"),
                               "freshness": served.get("freshness"), "voice": ed.get("voice"),
                               "test_edition": ed.get("test_edition")}
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning("desk edition summary: %s", exc)
    return desk


def _home_read() -> Optional[Dict[str, Any]]:
    """The one-paragraph market narrative, from the daily brief.

    Reads the brief from its store WITHOUT building it. brief_mod.state() would
    generate today's brief on a miss — a minute of feed fetches and several AI
    calls — and the landing page must never be the thing that triggers that. If
    today has not been written yet the panel is simply absent, and the Read tab
    is one click away to build it.
    """
    data = brief_mod._load(brief_mod.today_key())
    if not data:
        return None
    return {
        "day": data.get("day"),
        "summary": data.get("summary"),
        "overview": (data.get("overview") or {}).get("read")
        or (data.get("overview") or {}).get("summary"),
        "stories": _home_stories(data),
    }


# Desks whose stories are about the market rather than about one company or one
# agency. `regulatory` is excluded because it is an FDA and agency notice feed:
# measured, its top four entries were "FDA Rare Disease Innovation Hub" and
# three guidance agendas, which are not what is moving markets today.
_STORY_DESKS = ("markets", "economy", "analysis", "energy")


def _home_stories(brief: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The market's top stories for the landing page.

    Costs nothing: the brief is already loaded above, so this is a re-ranking of
    a list in memory rather than any kind of fetch.

    Ranked by `news.rank_wire` rather than taken off the top of the brief's own
    desks, because those are ordered by a per-source weight. Measured on the
    live wire that led with "Novo CEO tells CNBC why drugmaker is rebranding"
    and left "Ten-year Treasury yield hits 5%" further down, because CNBC
    outweighs Econbrowser. The slot is about what is moving markets, so the
    catalyst has to beat the masthead.
    """
    wires = brief.get("wires") or {}
    pool: List[Dict[str, Any]] = []
    for desk in wires.get("desks") or []:
        if desk.get("id") in _STORY_DESKS:
            pool.extend(desk.get("entries") or [])
    if not pool:
        return []
    return [
        {
            "title": row.get("title"),
            "url": row.get("url"),
            "source": row.get("source"),
            "published": row.get("published"),
            "tier": row.get("tier"),
            "tier_why": row.get("tier_why"),
            "age_words": row.get("age_words"),
            "catalysts": [c.get("type") for c in (row.get("catalysts") or [])],
        }
        for row in news_mod.rank_wire(pool, limit=3)
    ]


@app.get("/api/legal")
async def legal_notice() -> Dict[str, Any]:
    """The disclosures. Its own endpoint so a client consuming the JSON directly.
    Which is where the strike recommendations and the simulated ledger live — can
    surface them without scraping the page."""
    return legal.notice()


@app.get("/api/session")
async def session_state() -> Dict[str, Any]:
    """Which trading session is running right now. No ticker needed."""
    return session_mod.state()


@app.get("/api/session/{ticker}")
async def session_prices(ticker: str) -> Dict[str, Any]:
    """The session, plus the close-versus-current pair for one ticker.

    Its own endpoint because every tab wants it and it has to stay cheap — a
    single quote, not the whole analysis. The strip has to be right on the
    Earnings and Investing tabs too, not just Options.
    """
    def build() -> Dict[str, Any]:
        symbol = ticker.upper().strip()
        quote = PROVIDER.quote(symbol)
        # Tonight's overnight print, on a copy. This endpoint is polled every
        # minute by every tab, which makes it the refresh for the overnight line
        # at no extra request -- and `price_view` below is what draws the "AT
        # THE CLOSE / AFTER HOURS" block, the third place that showed Friday's
        # print as current on a Sunday night.
        started = session_mod.overnight_started_at()
        if started:
            try:
                found = overnight_mod.quotes([symbol]).get(symbol)
                own = dict(quote or {})
                if overnight_mod.attach(own, started, found):
                    quote = own
            except Exception as exc:                      # noqa: BLE001
                logging.getLogger("optic").info("overnight print skipped: %s", exc)
        # The profile rides along here rather than getting its own request: this
        # endpoint already fires on every ticker load from every tab, and a
        # business description is cached for a day so it costs nothing after the
        # first call.
        try:
            profile = YF_PROVIDER.profile(symbol)
        except Exception:
            profile = {}
        # A company's description from its latest annual report, when EDGAR
        # has one: dated, and current the day a new report is filed. Yahoo's
        # text is what is left when it has not (app/analytics/business.py).
        # Never a network call here: the lookup runs in the background and
        # lands on a later poll of this endpoint.
        if (profile or {}).get("is_company"):
            filing = business_mod.latest(symbol)
            if filing:
                profile = dict(profile, summary=filing["text"], summary_source={
                    k: filing.get(k) for k in ("form", "form_name", "filed", "period", "url")})
        return {
            "ticker": symbol,
            "session": session_mod.state(),
            "prices": session_mod.price_view(quote),
            "profile": profile,
            "name": quote.get("name"),
        }

    return await _run(build)


@app.get("/api/news/{ticker}")
async def news_panel(ticker: str, limit: int = Query(12, ge=1, le=30)) -> Dict[str, Any]:
    return await _run(news_mod.analyse, YF_PROVIDER, ticker.upper(), limit)


# ----------------------------------------------------------------- daily brief
#
# One shared brief per Eastern-time day, not a per-visitor feed: every reader of
# the tab sees the same page, which is what makes it a record rather than a
# search. Building is cheap (~1s warm) because the feed layer caches per source
# and the overview reuses a single batched history call.

@app.get("/api/desk/edition")
async def desk_edition() -> Dict[str, Any]:
    """The edition a reader should see now. Reads what is kept and never
    writes one: a page load cannot trigger a generation."""
    return desk_edition_mod.served(datetime.now(timezone.utc), session_mod)


@app.get("/api/desk/editions")
async def desk_editions(limit: int = Query(30, ge=1, le=120)) -> Dict[str, Any]:
    return {"editions": desk_edition_mod.archive(limit)}


@app.get("/api/desk/edition/{key}")
async def desk_edition_by_key(key: str) -> Dict[str, Any]:
    ed = desk_edition_mod.load(key)
    if not ed:
        raise HTTPException(status_code=404, detail="No edition {}.".format(key))
    return {"available": True, "edition": ed}


@app.post("/api/desk/edition/publish")
async def desk_edition_publish(request: Request, body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Write an edition now (admin). `slot` defaults to the one due; `force`
    replaces a kept edition; `test_label` marks it as a test edition."""
    _write_guard(request)
    slot = body.get("slot") or desk_edition_mod.due_slot(datetime.now(timezone.utc), session_mod) or "closed"
    if slot not in desk_edition_mod.SLOT_LABELS:
        raise HTTPException(status_code=422, detail="Unknown slot.")
    return await _run(_publish_edition, slot, bool(body.get("force")), body.get("test_label"))


@app.get("/api/brief")
async def daily_brief(
    day: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    force: bool = Query(False),
    cached: bool = Query(False, description="Serve only what is built; never build or write"),
) -> Dict[str, Any]:
    """Today's brief, or an archived day. `force` rebuilds today from source;
    `cached` never builds, so it cannot start a model write."""
    return await _run(brief_mod.state, YF_PROVIDER, day, force and not cached, cached)


@app.get("/api/brief/search")
async def brief_search(
    q: str = Query("", max_length=120),
    limit: int = Query(40, ge=1, le=100),
) -> Dict[str, Any]:
    """Search the headlines the brief is built from.

    Scoped to what the feed layer already holds — every source in the table,
    roughly the last few days — rather than the open web. That keeps it free, keeps
    it instant, and keeps every result attributable to a source the page already
    lists. The response reports how many stories were searched so the UI can say
    so instead of implying a web search.
    """
    return await _run(feeds_mod.search, q, limit)


# -------------------------------------------------------------- optic tracker
#
# The tracker is a single shared ledger, not a per-visitor portfolio, so every
# request sees exactly the same record. Scans are serialised behind a lock: a
# scan is a long chain of provider calls, and two overlapping scans could both
# see a ticker as un-held and open it twice.

_SCAN_LOCK = asyncio.Lock()


def _tracker_snapshot(ticker: str) -> Dict[str, Any]:
    """A scan needs the verdict, levels and entry plan — nothing else. Macro is
    skipped because it's identical for every ticker and costs a fetch each time,
    and earnings momentum because it isn't scored and would add three provider
    calls per name to a thirty-name shortlist.

    Company fundamentals go for the same reason and were the larger miss: five
    fetches a ticker against earnings momentum's three, so 150 of the scan's
    480 requests were being spent on a block the ledger does not read."""
    return _swing_snapshot(ticker, None, 4, False, include_earnings=False,
                           include_company=False)


@app.get("/api/tracker")
async def tracker_state(
    month: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}$",
                                 description="Month to detail, e.g. 2026-08"),
    book: Optional[str] = Query(None, description="conservative | balanced | aggressive"),
) -> Dict[str, Any]:
    """The ledger for one book. `month` selects which month's trades to detail;
    the monthly breakdown and all three books' headline figures are always
    included, so the selector and the comparison need no second request."""
    chosen = book if book in paper.BOOK_IDS else paper.DEFAULT_BOOK
    return await _run(paper.state, 60, month, chosen)


@app.post("/api/tracker/mark")
async def tracker_mark(request: Request) -> Dict[str, Any]:
    """Refresh marks on open positions without looking for new entries.

    Signed-in accounts only, at most every two minutes for anyone but the
    owner or the write token. See PUBLIC_MARK_EVERY_S."""
    if not _signed_in_or_operator(request):
        last = _PUBLIC_LAST.get("mark")
        since = (time.time() - last) if last else None
        wait = _wait_left(since, PUBLIC_MARK_EVERY_S)
        if wait:
            raise _cooldown_refusal("A refresh", since, wait)
    _PUBLIC_LAST["mark"] = time.time()
    async with _SCAN_LOCK:
        return await _run(paper.mark_open_positions, PROVIDER, _rate())


async def _do_scan(tickers: Optional[List[str]], trigger: str) -> Dict[str, Any]:
    # A manual scan too: it is its own task, and three hundred requests.
    _BACKGROUND_JOB.set(True)
    async with _SCAN_LOCK:
        result = await _run(
            paper.run_scan, _tracker_snapshot, PROVIDER, tickers, trigger, _rate()
        )
    _raise_scan_alerts(result)
    return result


def _raise_scan_alerts(result: Dict[str, Any]) -> None:
    """Record alerts for whatever the scan did.

    Server-side rather than in the browser, so the inbox fills whether or not
    anyone had the page open — which is the only version of this worth having.

    Wrapped because an alert is a nice-to-have and a scan is not: several minutes
    of provider calls must never be lost because a notification failed to write.
    """
    try:
        made = alerts_mod.from_scan(result or {})
        if made:
            logging.getLogger("uvicorn.error").info("alerts: recorded %s", made)
    except Exception as exc:  # noqa: BLE001 - never break a scan over an alert
        logging.getLogger("uvicorn.error").warning("alerts failed: %s", exc)
    # Emailed on a thread of its own: a mail server that is slow to answer must
    # not hold the scan lock, and the alerts are already stored either way.
    threading.Thread(target=_deliver_alerts, name="alert-mail", daemon=True).start()


def _deliver_alerts() -> None:
    """Email whatever the scan raised. See alerts.deliver_pending."""
    log = logging.getLogger("uvicorn.error")
    try:
        out = alerts_mod.deliver_pending()
    except Exception as exc:  # noqa: BLE001 - the inbox has them; mail is second
        log.warning("alert delivery failed: %s", exc)
        return
    if out.get("sent"):
        log.info("alerts: emailed %s", out["sent"])
    elif out.get("pending"):
        log.warning("alerts: %s not emailed: %s", out["pending"], out.get("reason"))


@app.post("/api/tracker/scan")
async def tracker_scan(request: Request,
                       payload: Optional[Dict[str, Any]] = Body(None)) -> Dict[str, Any]:
    """Start a scan and return immediately.

    A NASDAQ-wide scan screens ~3,000 symbols and then puts a shortlist through
    the full analysis — minutes, not seconds. Holding the HTTP request open for
    that long means a proxy timeout decides whether the scan is recorded, so the
    work runs as a task and the tab polls /api/tracker for progress instead.

    Signed-in accounts only, at most every half hour for anyone but the owner
    or the write token. See PUBLIC_TRACKER_SCAN_EVERY_S.
    """
    operator = _signed_in_or_operator(request)
    tickers = None
    # A list of the caller's own is the owner's: anyone else scans the book's
    # universe, so a visitor cannot put names of their choosing into the record.
    if payload and operator:
        raw = payload.get("watchlist") or payload.get("tickers")
        if raw:
            tickers = [str(t).upper().strip() for t in raw][:40]
    if _SCAN_LOCK.locked() or paper.progress().get("running"):
        raise HTTPException(status_code=409, detail="A scan is already running. Watch its progress above.")
    if not operator:
        since = paper.seconds_since_last_scan()
        wait = _wait_left(since, PUBLIC_TRACKER_SCAN_EVERY_S)
        if wait:
            raise _cooldown_refusal("A scan", since, wait)

    # Publish "running" before returning, not from inside the task: otherwise the
    # response says the scan isn't running and a UI that trusts that reply shows
    # nothing until its first poll lands.
    paper.mark_scan_queued("manual")
    task = asyncio.create_task(_do_scan(tickers, "manual"))
    # Keep a reference: a bare create_task can be garbage-collected mid-flight,
    # which cancels the scan silently.
    app.state.manual_scan = task

    def _log_failure(done: asyncio.Task) -> None:
        if done.cancelled():
            return
        exc = done.exception()
        if exc:
            logging.getLogger("uvicorn.error").warning("manual tracker scan failed: %s", exc)

    task.add_done_callback(_log_failure)
    return {"started": True, "progress": paper.progress()}


# How often the background loop runs. Marking is cheap and wants to be frequent
# so P&L on the tab isn't stale; a full scan screens the whole exchange and then
# runs the analytics stack over a shortlist, so it runs far less often.
TRACKER_MARK_MINUTES = float(os.environ.get("TRACKER_MARK_MINUTES", "20"))
TRACKER_SCAN_MINUTES = float(os.environ.get("TRACKER_SCAN_MINUTES", "240"))
TRACKER_AUTO = os.environ.get("TRACKER_AUTO", "true").strip().lower() != "false"
# The brief piggybacks on the tracker loop rather than running a second timer.
BRIEF_AUTO = os.environ.get("BRIEF_AUTO", "true").strip().lower() != "false"
# So do the readers' watches. A pass is one snapshot per distinct symbol under
# watch, so the interval has to exceed the worst-case pass or the next one
# starts while the last is still running: sixty symbols at roughly twenty
# seconds each is about twenty minutes, and thirty leaves headroom. More
# frequent passes would mostly write nothing anyway, since a watch reports at
# most once a day.
WATCH_RUN_MINUTES = float(os.environ.get("WATCH_RUN_MINUTES", "30"))
WATCH_AUTO = os.environ.get("WATCH_AUTO", "true").strip().lower() != "false"
# The pre-open anchor, in Eastern hours. 09:00 is half an hour before the open:
# late enough to have the overnight wires and any 08:30 release, early enough to
# be read before the bell.
BRIEF_ANCHOR_HOUR = int(os.environ.get("BRIEF_ANCHOR_HOUR", "9"))


def brief_anchor_due(now_et: datetime, last_anchor_day: Optional[str]) -> Optional[str]:
    """Should the brief be force-rebuilt now, and for which day?

    Returns the day stamp to record, or None. Extracted from the loop so the rule
    can be tested without waiting for 09:00 to come round.

    The rule is "once per Eastern day, at or after the anchor hour". A server that
    starts at 14:00 still gets one forced rebuild — a cached brief from before it
    booted is not what a reader wants — so the condition deliberately does not
    require the anchor window itself. What it must not do is call that a pre-open
    build, which is why the caller logs the actual clock time.
    """
    stamp = now_et.strftime("%Y-%m-%d")
    if last_anchor_day == stamp:
        return None
    return stamp if now_et.hour >= BRIEF_ANCHOR_HOUR else None


def _brief_anchor_day(now_et: datetime) -> Optional[str]:
    """The Eastern day whose anchor rebuild is known to have run, for brief_anchor_due.

    Held on app.state, which a restart empties, and Railway starts a new process
    on every deploy: so the loop's first pass, thirty seconds after each one,
    forced the day's brief again, a build measured at 24.2s on the live site
    (2026-09-28), several times on a day of several deploys, and while the
    first readers after the deploy were loading. The brief's own archive is on
    the volume and records when today's brief was last built, and one built at
    or after the anchor hour is everything the anchor asks for, whichever
    process built it. A build before the hour still does not count, and an
    archive that cannot be read counts as nothing built, which is the old
    behaviour."""
    known = getattr(app.state, "brief_anchor_day", None)
    today = now_et.strftime("%Y-%m-%d")
    if known == today:
        return known
    built = brief_mod.built_at(today)
    anchor = now_et.replace(hour=BRIEF_ANCHOR_HOUR, minute=0, second=0, microsecond=0)
    if built is not None and built >= anchor:
        app.state.brief_anchor_day = today
        return today
    return known


async def _tracker_loop() -> None:
    """Keep the ledger current on its own so the record accumulates whether or
    not anyone is looking at the page."""
    log = logging.getLogger("uvicorn.error")
    _BACKGROUND_JOB.set(True)
    await asyncio.sleep(30)  # let startup finish before touching the network

    # Seed from the ledger, not from zero. A full scan is a few minutes of
    # provider calls, and starting the clock at zero meant every restart fired
    # one — which on a platform that restarts on each deploy is a scan nobody
    # asked for, on stale conditions, at the worst possible moment.
    loop_now = asyncio.get_running_loop().time()
    age = paper.seconds_since_last_scan()
    last_scan = loop_now - age if age is not None else 0.0

    # Whether the previous pass saw a live tape, so the close can be detected and
    # marked once instead of the loop re-reading the same stale quotes all night.
    was_open = paper.market_open_et()

    while True:
        try:
            now = asyncio.get_running_loop().time()
            is_open = paper.market_open_et()
            just_closed = was_open and not is_open
            was_open = is_open

            # Delete expired sessions, one-time tokens and rate-limit rows.
            # Above the market-hours gate on purpose: people sign in at the
            # weekend, and an expired session row that is never deleted is a row
            # standing one correct expiry check away from being a valid login.
            # Hourly — the rows are tiny and the work is a handful of indexed
            # DELETEs.
            last_sweep = getattr(app.state, "last_account_sweep", None)
            if last_sweep is None or now - last_sweep > 3600:
                try:
                    await _run(accounts_db.sweep)
                    app.state.last_account_sweep = now
                except Exception as exc:
                    log.warning("accounts sweep failed: %s", exc)

            # Snapshot the ledger, above the market-hours gate for the same
            # reason as the brief: the `continue` for a closed market would
            # otherwise skip it every evening and all weekend, and a backup that
            # only runs while the market is open is not a backup.
            if snapshots.due(getattr(app.state, "last_snapshot", None), now):
                try:
                    await _run(snapshots.take)
                    app.state.last_snapshot = now
                except Exception as exc:
                    log.warning("ledger snapshot failed: %s", exc)
            # accounts.db on its own clock, so a failure in one copy never
            # skips the other (readiness audit 2026-10-23, F-40).
            if snapshots.due(getattr(app.state, "last_accounts_snapshot", None), now):
                try:
                    await _run(snapshots.take_accounts)
                    app.state.last_accounts_snapshot = now
                except Exception as exc:
                    log.warning("accounts snapshot failed: %s", exc)

            # Keep the daily brief's archive complete — before the market-hours
            # gate below, deliberately.
            #
            # The tab rebuilds on load, which is enough to *serve* a brief but not
            # to *record* one: a day nobody opened the tab would have no row at
            # all, leaving gaps in what is meant to be a daily record. Placed
            # after the gate it was worse than useless — the `continue` for a
            # closed market skipped it every evening and all weekend, which is
            # precisely when news still arrives and no reader is around to
            # trigger a build. Nearly free: state() returns the cached payload
            # untouched until it ages past BRIEF_REBUILD_MINUTES.
            if BRIEF_AUTO:
                # A forced rebuild once per day at the pre-open anchor, and the
                # ordinary cache-aged refresh otherwise.
                #
                # The opportunistic refresh alone was not a guarantee. It rebuilds
                # when the cached payload ages past BRIEF_REBUILD_MINUTES, which
                # depends on when the loop happens to tick — so the read a user
                # opens at 09:05 could have been assembled at 08:20, before the
                # last hour of overnight wires and any pre-market release. The
                # anchor makes one build a fixed part of the day: 09:00 Eastern,
                # half an hour before the open, forced so it re-reads the feeds
                # rather than serving a cached brief.
                try:
                    now_et = datetime.now(timezone.utc).astimezone(session_mod.ET)
                    stamp = brief_anchor_due(now_et, _brief_anchor_day(now_et))
                    await _run(brief_mod.state, YF_PROVIDER, None, bool(stamp))
                    if stamp:
                        app.state.brief_anchor_day = stamp
                        # The actual clock time, not the word "pre-open": on a
                        # server that booted at 14:00 this is the day's forced
                        # rebuild and nothing about it was before the open.
                        log.info("brief: forced daily rebuild for %s at %s ET",
                                 stamp, now_et.strftime("%H:%M"))
                except Exception as exc:  # noqa: BLE001 - never break the loop
                    log.warning("brief refresh failed: %s", exc)

            # The briefing's saved readings: earnings dates, filings and share
            # counts for every name somebody keeps or has asked about, once each
            # settled session. Behind WATCH_AUTO with the other jobs that spend
            # provider calls on a schedule; up to four calls a name.
            if WATCH_AUTO:
                try:
                    due_read = signal_followup_due(
                        datetime.now(timezone.utc).astimezone(session_mod.ET),
                        getattr(app.state, "briefing_read", None))
                    if due_read:
                        passes = getattr(app.state, "briefing_passes", {})
                        passes = {due_read: passes.get(due_read, 0) + 1}
                        app.state.briefing_passes = passes
                        names = briefing_mod.reading_order(_all_watch_symbols(),
                                                           briefing_mod.recently_requested())
                        out = await _run(briefing_mod.capture, YF_PROVIDER, names, due_read)
                        # Done for the session only when nobody is left, or
                        # after the last batch it is allowed.
                        if not out["remaining"] or passes[due_read] >= BRIEFING_MAX_PASSES:
                            app.state.briefing_read = due_read
                        if out["saved"] or out["remaining"]:
                            log.info("briefing: saved %s readings for %s, %s still to read",
                                     out["saved"], due_read, out["remaining"])
                except Exception as exc:  # noqa: BLE001 - never break the loop
                    log.warning("briefing readings failed: %s", exc)

            # Signal history follow-ups, once each settled session. Above the
            # market-hours gate: the candle they read settles after the close,
            # when the gate below is shut, and a deploy at the weekend should
            # not wait for Monday's close to catch up.
            try:
                due = signal_followup_due(
                    datetime.now(timezone.utc).astimezone(session_mod.ET),
                    getattr(app.state, "signals_followed_up", None))
                if due:
                    app.state.signals_followed_up = due
                    out = await _run(signal_history.followup_all, _signal_bars)
                    if out["events_added"]:
                        log.info("signals: %s followed up to %s, %s events added",
                                 out["signals"], due, out["events_added"])
            except Exception as exc:  # noqa: BLE001 - never break the loop
                log.warning("signal follow-up failed: %s", exc)

            # Nothing to do overnight or at the weekend. Prices don't move, so
            # marking would re-read the same close and a scan would take entries
            # at a price nobody could have traded. The one exception is the first
            # pass after the close, which captures the settled marks.
            if not is_open and not just_closed:
                await asyncio.sleep(TRACKER_MARK_MINUTES * 60)
                continue

            due_for_scan = is_open and (now - last_scan) >= TRACKER_SCAN_MINUTES * 60
            async with _SCAN_LOCK:
                if due_for_scan:
                    result = await _run(
                        paper.run_scan, _tracker_snapshot, PROVIDER, None, "scheduled", _rate()
                    )
                    last_scan = now
                    _raise_scan_alerts(result)
                    log.info(
                        "tracker scan: considered %s, opened %s, closed %s",
                        result["considered"], result["opened"], result["closed"],
                    )
                else:
                    await _run(paper.mark_open_positions, PROVIDER, _rate())
                    if just_closed:
                        log.info("tracker: marked final closing prices")

            # The readers' own watches, on the same clock.
            #
            # Without this the runner is a job nobody calls: /api/watches/run
            # exists and is tested, and the only thing that ever invoked it was
            # curl, so a watch could only fire if somebody happened to trigger
            # a pass by hand. The whole point of evaluating server-side is
            # being told about a move you were not watching.
            #
            # Inside the market-hours gate, deliberately. Every condition but
            # earnings_near reads a price or a technical, and both are the same
            # number all weekend, so a pass then spends provider calls to
            # re-read Friday's close. The cost of that choice is a
            # calendar-only condition landing up to a day late at a weekend,
            # which for a seven-day earnings window is not a miss.
            #
            # Its own interval rather than the mark cadence. A pass is one
            # snapshot per distinct symbol under watch at roughly twenty
            # seconds each, capped at sixty symbols, so the worst case is about
            # twenty minutes of provider calls: an interval shorter than that
            # would start the next pass while the last one was still running.
            # Thirty leaves headroom, and the once-per-day dedupe means more
            # frequent passes would mostly write nothing anyway.
            # And one pass as the session closes. A swing setup triggers on the
            # completed daily candle, which exists from 4:00pm; waiting for the
            # next session's first pass would deliver it the following morning.
            if WATCH_AUTO and (is_open or just_closed):
                last_watch = getattr(app.state, "last_watch_run", None)
                if just_closed or last_watch is None or now - last_watch >= WATCH_RUN_MINUTES * 60:
                    app.state.last_watch_run = now
                    try:
                        out = await _run(watch_runner.run_once, _watch_snapshot)
                        if out["hits"] or out["failed_symbols"] or out["skipped_symbols"]:
                            log.info(
                                "watches: %s symbols, %s checked, %s fired, failed %s, "
                                "%s left for the next pass",
                                out["symbols"], out["watches_checked"],
                                out["hits"], out["failed_symbols"] or "none",
                                out["skipped_symbols"],
                            )
                    except Exception as exc:  # noqa: BLE001 - never break the loop
                        log.warning("watch run failed: %s", exc)

        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a failed pass must not kill the loop
            log.warning("tracker loop pass failed: %s", exc)
        await asyncio.sleep(TRACKER_MARK_MINUTES * 60)


# The catalyst loop looks at the clock this often. It is not how often it scans
# (that is CATALYST_SCAN_HOURS, read against the store), so a look that finds
# nothing due costs two indexed reads.
CATALYST_CHECK_MINUTES = 15
# After the warm-up and the tracker's first pass, which are racing a visitor;
# this is racing nobody.
CATALYST_BOOT_DELAY = 90

# The House disclosures, read to the end of the year by the server itself.
# Off with CONGRESS_BACKFILL=false, which puts the downloads back on readers'
# requests, a batch per stale read, as they were.
CONGRESS_BACKFILL = os.environ.get("CONGRESS_BACKFILL", "true").strip().lower() != "false"
CONGRESS_BOOT_DELAY = 20
# Between batches while there is a backlog. A batch is FETCH_BUDGET filings
# with a REQUEST_GAP between each, about fifteen seconds, so the whole year of
# 400 is read in about ten minutes and never in one burst.
CONGRESS_BATCH_PAUSE = 20

# The analyst actions feed, read by the server the same way: a batch of names,
# a pause, the next batch, until every covered name has been read within
# analysts_mod.REFRESH_HOURS; then a look every ANALYSTS_IDLE seconds for names
# falling due. A name is one request through the provider's limiter, which
# puts a background job behind any reader. Off with ANALYSTS_FEED=false.
ANALYSTS_FEED = os.environ.get("ANALYSTS_FEED", "true").strip().lower() != "false"
ANALYSTS_BOOT_DELAY = 90
ANALYSTS_BATCH = 20
ANALYSTS_BATCH_PAUSE = 15
ANALYSTS_IDLE = 1800


async def _catalyst_loop() -> None:
    """Keep the catalyst library current whether or not anyone presses Scan.

    The button was the only way in, and on a host it needs the write token, so
    the live library held nothing at all and the local one was six weeks old.
    Its own task rather than a leg of `_tracker_loop`: a scan is one model call
    that can take a minute or more, and the tracker's marks should not wait on
    it, nor should TRACKER_AUTO=false switch the library off with it.
    """
    log = logging.getLogger("uvicorn.error")
    _BACKGROUND_JOB.set(True)
    await asyncio.sleep(CATALYST_BOOT_DELAY)
    while True:
        try:
            out = await _run(catalysts_mod.run_if_due)
            if out is not None and out.get("available"):
                log.info("catalyst scan: %s stories, %s catalysts (%s new), %s written",
                         out["scanned"], out["identified"], out["new"], out["written"])
            elif out is not None:
                log.warning("catalyst scan did not complete: %s", out.get("reason"))
        except asyncio.CancelledError:                          # noqa: PERF203
            raise
        except Exception as exc:                                # noqa: BLE001
            log.warning("catalyst scan pass failed: %s", exc)
        await asyncio.sleep(CATALYST_CHECK_MINUTES * 60)


# The data every first load shares, kept fresh while anyone is reading.
#
# The macro basket and the sector funds' board are one download each, cached
# for five minutes, and whichever reader's load found them expired paid for the
# refetch: the macro leg was 3.0s to 3.2s of loads that were otherwise 1.5s on
# the live site (ROST, TTWO, 2026-09-28), and the FRED calendar 3.2s of
# another. Once warm they cost 0.07s, 0.001s and 0.006s. So a loop refetches
# them in the jobs' lane before they expire (yf.refreshing_early): once at
# boot, so the first reader after a deploy finds them ready, and after that
# only while someone has loaded a symbol in the last KEEP_WARM_IDLE seconds,
# because refetching baskets nobody is reading would be traffic for nothing.
KEEP_WARM_SECONDS = 60
KEEP_WARM_IDLE = 15 * 60
KEEP_WARM_BOOT_DELAY = 5
_KEEP_WARM: Dict[str, float] = {"read_at": 0.0}


# The written desk note, by the keep-warm job: its first write of the day and its rewrites when the tape has moved past
# it, both still bounded on disk (DESK_MAX_ATTEMPTS, DESK_REWRITES_PER_DAY). The job runs only while readers are
# around (KEEP_WARM_IDLE), so a quiet night still costs nothing; Home itself only reads what is kept (BUG-032).
# "false" leaves Home on the assembled desk.
DESK_PROSE_AUTO = os.environ.get("DESK_PROSE_AUTO", "true").strip().lower() not in ("0", "false", "no", "off")


def _warm_shared() -> None:
    """The ticker build's shared legs, each refetched if near its expiry, and the desk note."""
    log = logging.getLogger("uvicorn.error")
    macro_out: Dict[str, Any] = {}
    with yf_provider_mod.refreshing_early():
        for name, fn in (("macro", lambda: macro_out.update(macro=macro_mod.analyse(YF_PROVIDER))),
                         ("sector board", lambda: sector_board_mod.build(YF_PROVIDER)),
                         ("SPY", lambda: YF_PROVIDER.history("SPY", period="6mo", interval="1d")),
                         ("calendar", _macro_calendar_rows)):
            try:
                fn()
            except Exception as exc:                            # noqa: BLE001
                log.info("keep-warm %s skipped: %s", name, exc)
    if DESK_PROSE_AUTO and ai.available().get("enabled") is True:
        try:
            _morning_desk(macro_out.get("macro"), write=True)
        except Exception as exc:                                # noqa: BLE001
            log.info("keep-warm desk note skipped: %s", exc)


async def _congress_loop() -> None:
    """Read the year's House disclosures through, then keep up with new ones.

    The backlog was filled only by readers, one batch per visit at most every
    six hours, and was never finished: 113 of 403 filings were read on the day
    Nancy Pelosi's July purchases of BE were asked about, and her June and
    January filings had not been fetched at all. A batch, a pause, the next
    batch, until nothing is left; then the index is checked every six hours,
    as it was. Off the event loop, like every other fetch here.
    """
    log = logging.getLogger("uvicorn.error")
    _BACKGROUND_JOB.set(True)
    await asyncio.sleep(CONGRESS_BOOT_DELAY)
    while True:
        try:
            out = await _run(congress_mod.refresh)
            if out.get("available") is False:
                log.info("congress backfill: %s", out.get("reason"))
        except asyncio.CancelledError:                          # noqa: PERF203
            raise
        except Exception as exc:                                # noqa: BLE001
            log.info("congress backfill pass failed: %s", exc)
        await asyncio.sleep(CONGRESS_BATCH_PAUSE if congress_mod.backlog()
                            else congress_mod.INDEX_TTL)


def _analyst_coverage() -> List[str]:
    """The names the analyst feed reads: the curated large caps, then the
    ranked names by dollar volume (see analysts_mod.coverage)."""
    ranked = (_cached_ranking() or {}).get("ranked") or []
    return analysts_mod.coverage(ranked, paper.CURATED_STOCKS)


async def _analysts_loop() -> None:
    """Keep the analyst feed read through, a batch at a time."""
    log = logging.getLogger("uvicorn.error")
    _BACKGROUND_JOB.set(True)
    await asyncio.sleep(ANALYSTS_BOOT_DELAY)
    while True:
        pause = ANALYSTS_IDLE
        try:
            symbols = await _run(_analyst_coverage)
            out = await _run(analysts_mod.refresh, YF_PROVIDER, symbols, ANALYSTS_BATCH)
            if out.get("read") and await _run(analysts_mod.due, symbols):
                pause = ANALYSTS_BATCH_PAUSE
        except asyncio.CancelledError:                          # noqa: PERF203
            raise
        except Exception as exc:                                # noqa: BLE001
            log.info("analyst feed pass failed: %s", exc)
        await asyncio.sleep(pause)


async def _keep_warm_loop() -> None:
    _BACKGROUND_JOB.set(True)
    await asyncio.sleep(KEEP_WARM_BOOT_DELAY)
    first = True
    while True:
        try:
            if first or time.time() - _KEEP_WARM["read_at"] < KEEP_WARM_IDLE:
                await _run(_warm_shared)
            first = False
        except asyncio.CancelledError:                          # noqa: PERF203
            raise
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").info("keep-warm pass failed: %s", exc)
        await asyncio.sleep(KEEP_WARM_SECONDS)


async def _warm_home() -> None:
    """Build the landing page's two slow payloads at boot, so no reader does.

    /api/home is six legs and three of them reach the network. Measured on the
    live server: 7.35s on the first request after a restart, 0.6s on every one
    after it. This platform restarts on every deploy, so without this the first
    person to open the site after a deploy pays the entire cold cost -- and the
    landing page is the most requested endpoint in the app, so that person is
    also the most likely one to exist.

    Two seconds of delay first, for the reason `_tracker_loop` waits thirty:
    let the server finish binding before it starts pulling on the network. Two
    rather than thirty because this one is racing an actual visitor.

    Failures are swallowed and logged at info. This is a head start, not a
    dependency: every leg already reports its own absence when a reader asks
    for real, and a warm-up that raised would take the process down with it.
    """
    log = logging.getLogger("uvicorn.error")
    # In the jobs' lane, all of it. Only the board's earnings scan was, and the
    # homepage build ahead of it spent a reader's allowance at boot: a cold
    # load a second after another, twelve seconds after a restart, was held
    # at the limiter for up to 3.9s (STX, 2026-09-28). A reader who opens the
    # homepage meanwhile fetches what is missing at a reader's priority.
    _BACKGROUND_JOB.set(True)
    try:
        await asyncio.sleep(2)
        await home_summary()
        log.info("home payload warmed")
        # The board as well: it is on the same first screen and its earnings
        # leg is 66s cold. Built after the home payload rather than beside
        # it, because both pull on the same provider and racing them at boot
        # would just make the first reader wait for a busier thread pool.
        await priority_board()
        busy = _BOARD_BUSY.get("priority")
        if busy is not None:
            await busy
        log.info("priority board warmed")
        # This week's and next week's report lists, the two Home shows.
        for off in (0, 1):
            await earnings_week_calendar(offset=off, quick=False)
            busy = [t for k, t in _BOARD_BUSY.items() if k.startswith("earnings-week-")]
            for t in busy:
                await t
        log.info("earnings weeks warmed")
    except asyncio.CancelledError:                              # noqa: PERF203
        raise
    except Exception as exc:                                    # noqa: BLE001
        log.info("warm-up skipped: %s", exc)


async def _flush_feedback() -> None:
    """Send the problem reports that were filed before there was an address.

    A report is stored first and emailed second, and the email is allowed to
    fail, so any window where FEEDBACK_EMAIL_TO or the SMTP settings were
    missing leaves a backlog that nothing retries: `submit` only ever sends the
    report in its own hand. Boot is the natural moment to clear it, because
    setting those variables on this platform *is* a restart -- the backlog goes
    out as a consequence of configuring the thing that was missing, rather than
    waiting for someone to remember a maintenance call.

    Thirty seconds first, for the reason `_tracker_loop` waits: let the server
    bind and let `_warm_home` have the thread pool, since that one is racing an
    actual visitor and this one is racing nobody. These reports have waited
    considerably longer than thirty seconds already.

    Off the event loop because `flush` opens SMTP connections, and it stops on
    its own first failure, so a relay that is down costs one connection attempt
    rather than two hundred. Swallowed and logged like the warm-up: mail that
    cannot go out must not take the terminal down with it.
    """
    log = logging.getLogger("uvicorn.error")
    try:
        await asyncio.sleep(30)
        # Checked before the sleep would have been wrong and before the call is
        # only a saving: unconfigured is the normal state here and `flush` would
        # otherwise count the backlog on every boot to report a number nobody
        # reads. Configured is the rare case, so pay the query there.
        if not feedback_mod.configured().get("available"):
            return
        out = await _run(feedback_mod.flush)
        if out.get("sent"):
            log.info("feedback backlog: %d sent, %d still pending",
                     out["sent"], out.get("pending", 0))
        elif out.get("pending"):
            log.warning("feedback backlog: %d report(s) could not be sent",
                        out["pending"])
    except asyncio.CancelledError:                              # noqa: PERF203
        raise
    except Exception as exc:                                    # noqa: BLE001
        log.info("feedback flush skipped: %s", exc)


# The daily Optic Desk edition (app/desk/). Off unless DESK_EDITION_AUTO is
# set, because each written edition is a paid call (about 15,000 input and up
# to 8,000 output tokens on Opus, roughly $0.15 to $0.25, plus at most one
# repair). Checked every five minutes; a slot is written once, claimed on disk,
# so a deploy or a second process cannot write it again.
DESK_EDITION_AUTO = os.environ.get("DESK_EDITION_AUTO", "false").strip().lower() in ("1", "true", "yes", "on")
DESK_EDITION_POLL_SECONDS = 300


def _edition_writer():
    return ai.write_edition if ai.available().get("enabled") is True else None


def _publish_edition(slot: str, force: bool = False, test_label: Optional[str] = None) -> Dict[str, Any]:
    return desk_edition_mod.publish(
        _desk_sources(), slot, writer=_edition_writer(), force=force, test_label=test_label,
        claim=lambda key: ai_store.claim("edition", key, desk_edition_mod.MAX_ATTEMPTS,
                                         desk_edition_mod.RETRY_SECONDS))


async def _edition_loop() -> None:
    await asyncio.sleep(30)
    while True:
        try:
            slot = desk_edition_mod.due_slot(datetime.now(timezone.utc), session_mod)
            if slot:
                key = desk_edition_mod.edition_key(
                    datetime.now(timezone.utc).astimezone(session_mod.ET).date(), slot)
                if not desk_edition_mod.load(key):
                    await _run(_publish_edition, slot)
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("desk edition loop: %s", exc)
        await asyncio.sleep(DESK_EDITION_POLL_SECONDS)


# DoltHub's daily volatility history (app/dolthub_vol.py). Off unless
# OPTIC_DOLTHUB is set: the data is CC BY-SA 4.0, and showing it publicly is
# the owner's decision. A first run backfills two years in the background
# (about a thousand small requests); after that, a few requests a day.
DOLTHUB_SYNC_SECONDS = 6 * 3600


async def _dolthub_loop() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            res = await asyncio.to_thread(dolthub_vol_mod.sync)
            logging.getLogger("uvicorn.error").info("dolthub sync: %s", res)
            if res.get("pending"):
                await asyncio.sleep(120)        # stopped on an error; try the rest soon
                continue
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("dolthub loop: %s", exc)
        await asyncio.sleep(DOLTHUB_SYNC_SECONDS)


# The forward research archive (app/research_book.py). Off unless
# OPTIC_RESEARCH_BOOK is set: once a trading day after the close it reads a
# year of daily bars for the curated list (about a hundred requests, mostly
# from the cache the scan already filled) and takes one swing snapshot per
# trigger, which is usually a handful. It never calls a model.
RESEARCH_BOOK_POLL_SECONDS = 15 * 60


def _research_book_history(symbol: str):
    return PROVIDER.history(symbol, period="2y", interval="1d")


def _research_book_releases(symbol: str):
    def cik(sym):
        blob = feeds_mod.fetch_json(catalysts_mod.TICKER_MAP_URL, catalysts_mod.TICKER_MAP_TTL, key="sec:tickers")
        for row in (blob or {}).values():
            if isinstance(row, dict) and str(row.get("ticker", "")).upper() == sym.upper():
                return row.get("cik_str")
        return None

    def fetch(url):
        req = urllib.request.Request(url, headers={"User-Agent": feeds_mod.USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as fh:
            return json.loads(fh.read().decode("utf-8", "replace"))

    # A filing's index page, for its acceptance time in Eastern time. The polite fetch spaces requests
    # to sec.gov; nothing is kept here, because research_book keeps the time it reads.
    def fetch_text(url):
        return feeds_mod.fetch_text(url, 0, timeout=20, store=False)

    return research_book_mod.sec_releases(symbol, cik, fetch, fetch_text)


async def _research_book_loop() -> None:
    await asyncio.sleep(90)
    while True:
        try:
            if await _run(research_book_mod.due):
                res = await _run(research_book_mod.run_daily, _research_book_history,
                                 list(paper.CURATED_UNIVERSE), list(paper.CURATED_FUNDS),
                                 _tracker_snapshot, _research_book_releases)
                logging.getLogger("uvicorn.error").info("research book: %s", res)
        except Exception as exc:                                # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("research book loop: %s", exc)
        await asyncio.sleep(RESEARCH_BOOK_POLL_SECONDS)


@app.get("/api/research-book")
async def research_book_state() -> Dict[str, Any]:
    """The forward research archive: candidates recorded today, open and recent shadow trades,
    and what the research found. Reads the archive only, so it costs no provider or model call."""
    return await _run(research_book_mod.state)


@app.on_event("startup")
async def _start_tracker() -> None:
    _install_reader_pool()
    paper.init_db()
    # Held on the app so the reference isn't garbage-collected mid-flight --
    # asyncio keeps only a weak reference to a bare create_task.
    app.state.warm_task = asyncio.create_task(_warm_home())
    app.state.feedback_task = asyncio.create_task(_flush_feedback())
    app.state.catalyst_task = asyncio.create_task(_catalyst_loop())
    app.state.keepwarm_task = asyncio.create_task(_keep_warm_loop())
    if CONGRESS_BACKFILL:
        app.state.congress_task = asyncio.create_task(_congress_loop())
    if ANALYSTS_FEED:
        app.state.analysts_task = asyncio.create_task(_analysts_loop())
    if TRACKER_AUTO:
        # Held on the app so the reference isn't garbage-collected mid-flight.
        app.state.tracker_task = asyncio.create_task(_tracker_loop())
    if DESK_EDITION_AUTO:
        app.state.edition_task = asyncio.create_task(_edition_loop())
    if SHORTLIST_AUTO:
        app.state.shortlist_task = asyncio.create_task(_shortlist_loop())
    if research_book_mod.enabled():
        app.state.research_book_task = asyncio.create_task(_research_book_loop())
    # OPTIC_DOLTHUB_SYNC=false reads the store without filling it (a second
    # process beside one that already is).
    if dolthub_vol_mod.enabled() and os.environ.get("OPTIC_DOLTHUB_SYNC", "true").strip().lower() != "false":
        app.state.dolthub_task = asyncio.create_task(_dolthub_loop())


@app.on_event("shutdown")
async def _stop_tracker() -> None:
    # All five. A warm-up still sleeping when the server is told to stop would
    # otherwise keep the loop alive for its remaining two seconds and log a
    # "task was destroyed but it is pending" on the way out, and the feedback
    # flush sleeps fifteen times longer than that.
    for name in ("tracker_task", "warm_task", "feedback_task", "catalyst_task",
                 "keepwarm_task", "edition_task", "congress_task", "analysts_task", "dolthub_task",
                 "shortlist_task"):
        task = getattr(app.state, name, None)
        if task:
            task.cancel()
    # the shared Anthropic clients' connection pools (app/ai.py, 2026-11-23)
    ai.close_shared_clients()


# --------------------------------------------------- naming a ticker in chat

# App jargon that is also a plausible ticker symbol. Without this, "what is the
# GEX saying" fetches whatever ticker happens to be called GEX and answers a
# question nobody asked.
_CHAT_NOT_TICKERS = {
    "GEX", "IV", "HV", "RSI", "MACD", "ATR", "EMA", "SMA", "VWAP", "DTE", "OI",
    "CPI", "PPI", "FOMC", "COT", "JOLTS", "GDP", "PCE", "ETF", "API", "USD",
    "PM", "AM", "ET", "EOD", "ITM", "OTM", "ATM", "PNL", "YTD", "EPS", "PE",
    "AI", "US", "UK", "EU", "CEO", "CFO", "SEC", "FED", "AND", "OR", "VS",
    "THE", "A", "I", "IT", "ON", "ALL", "FOR", "PUT", "CALL", "BUY", "SELL",
}

# One lookup per message. Each analysis is a full chain fetch — several seconds
# and real quota — so "compare these six names" deliberately does not trigger six.
_CHAT_MAX_LOOKUPS = 1
# How long the chat waits for a named ticker's snapshot before calling the model without it. Cold, the
# snapshot (four expiries and the macro read) took 108 s on the dev server (2026-10-19), all of it before
# the model was asked anything, so the reader watched "Thinking" for nearly two minutes. Past the budget
# Milo is told the data was not fetched in time and uses its tools, which carry their own limits; the
# fetch carries on in the background and warms the cache for them.
_CHAT_AUTOLOAD_BUDGET = 20.0


_NOT_SYMBOL_WORDS = {"CEO", "CFO", "COO", "USA", "FAQ", "LLC", "INC", "THE", "AND", "BUY", "SELL", "HOLD", "NYSE",
                     "SEC", "IPO", "WHY", "HOW", "WHAT", "NOT", "YES", "ALL", "ANY", "FED", "OPEC", "FDA", "TTM"}


def _unknown_symbols(text: str, known: List[str]) -> List[str]:
    """All-capital tokens of three to six letters that look like a ticker and are not one Optic knows."""
    out: List[str] = []
    for token in re.findall(r"\$?\b[A-Z]{3,6}\b(?![.\-][A-Z])", text or ""):   # BRK of BRK-A is not a symbol of its own
        t = token.lstrip("$")
        if t in known or t in out or t in _CHAT_NOT_TICKERS or t in _NOT_SYMBOL_WORDS:
            continue
        out.append(t)
    return out[:3]


def _named_and_unknown(text: str) -> Tuple[List[str], List[str]]:
    named = _symbols_in(text)
    return named, _unknown_symbols(text, named)


def _symbols_in(text: str) -> List[str]:
    """Uppercase tokens in a message that are really tradeable symbols."""
    out: List[str] = []
    for token in re.findall(r"\b[A-Z][A-Z.\-]{0,5}\b", text or ""):
        token = token.strip(".-")
        if len(token) < 2 or token in _CHAT_NOT_TICKERS or token in out:
            continue
        # Validated against the real symbol directory rather than a regex guess:
        # a match must be the exact symbol, not merely a search hit.
        try:
            hits = universe_mod.search(token, limit=3)
        except Exception:
            continue
        if any((h.get("symbol") or "").upper() == token for h in hits):
            out.append(token)
    return out


# Phrases that mean "give me candidates" rather than "tell me about X".
_IDEA_HINTS = (
    "recommend", "suggest", "ideas", "candidates", "what should i", "what would you",
    "any setups", "possible swings", "swings to take", "watchlist", "screen for",
    "opportunities", "best plays", "what looks good", "anything worth",
)


def _wants_candidates(text: str) -> bool:
    low = (text or "").lower()
    return any(h in low for h in _IDEA_HINTS)


# Intraday shapes for the 1D and 5D pills. Two specs rather than one, because a
# single interval cannot serve both: 1-minute bars over five days is ~1,950
# points for a chart a few hundred pixels wide, and 15-minute bars over one day
# is 26 points, which is not a chart. Each range gets the interval that makes it
# readable.
# The intraday ladder, keyed by the bar size in minutes.
#
# Every pair here was probed against the live feed on AAPL before being
# offered, because an interval the provider silently refuses renders as "no
# intraday bars" and reads as a broken symbol rather than an unsupported
# timeframe. Bars returned, and the gap between consecutive stamps matched the
# interval in each case -- including 4h, which is not in yfinance's documented
# list and does come back as genuine four-hour buckets: 43 bars over a month
# at exactly 04:00:00 spacing, two per session at 09:30 and 13:30.
#
# The period attached to each is a default window rather than the provider's
# maximum. It is chosen to land between roughly 250 and 550 bars, which is a
# readable chart: 1m over its full 7-day allowance is 2,464 bars, and at that
# density a candle is a hairline. The maxima the feed enforces are wider --
# 7d for 1m, 60d for 5m through 30m, 730d for 60m -- and are what would cap a
# zoom, not what is fetched up front.
# Keyed in minutes, not `1m`/`4h`. `1m` is already a chart RANGE key meaning
# one month on the client, and both lists are looked up by the same string:
# the 1M range pill would have loaded a one-minute chart. See CHART_INTERVALS.
INTRADAY_SPECS = {
    # `windows` are the lookbacks each size offers, as 1D offers 1M to All.
    # Measured on PLTR: the feed serves up to 7 days of 1m bars, 60 days at 5m
    # to 30m and two years at 1h and 4h. Capped nearer 2,000 bars than the
    # feed's limit (5m over 60 days is 4,680), because every one is drawn and
    # redrawn on each zoom step.
    "1": {"period": "1d", "interval": "1m", "windows": ["1d", "5d"]},
    "5": {"period": "5d", "interval": "5m", "windows": ["1d", "5d", "1mo"]},
    "15": {"period": "1mo", "interval": "15m", "windows": ["5d", "1mo", "60d"]},
    "30": {"period": "1mo", "interval": "30m", "windows": ["5d", "1mo", "60d"]},
    "60": {"period": "3mo", "interval": "60m", "windows": ["1mo", "3mo", "6mo", "1y"]},
    "240": {"period": "1y", "interval": "4h", "windows": ["3mo", "6mo", "1y", "2y"]},
    # The two keys the range pills used before the ladder existed. Kept as
    # aliases: a client holding a stored preference or a page mid-session still
    # asks for these, and answering them costs two entries.
    "1d": {"period": "1d", "interval": "5m"},
    "5d": {"period": "5d", "interval": "15m"},
}


def intraday_spec(key: str, window: str = "", session: str = "") -> Optional[Dict[str, Any]]:
    """The spec for an intraday size, with its window if it is one of the
    size's own; None for an unknown size or a window it does not offer. One
    function for the bars, the studies and the trend lines, so the three are
    always computed on the same frame.

    `view` is the size's own window, the one it opens on, whatever longer
    history was asked for behind it. `prepost` is the session: "extended" adds
    the pre- and post-market bars, and anything else is the regular session,
    which is what every chart drew before there was a choice."""
    spec = INTRADAY_SPECS.get((key or "").lower())
    if not spec:
        return None
    extra = {"view": spec["period"], "prepost": (session or "").lower() == "extended"}
    win = (window or "").lower()
    if not win or win == spec["period"]:
        return {**spec, **extra}
    if win not in spec.get("windows", ()):
        return None
    return {**spec, **extra, "period": win}


def intraday_view_start(stamps: List[Any], period: str) -> int:
    """Where a size's own window starts in a longer history: the index of the
    first bar of `period`, counted back from the newest bar.

    A count of days is a count of sessions, which is how the feed reads "5d"
    (measured: five dates at 5m); months and years are calendar, as the feed
    reads "1mo" (the 1st of the month to the 30th)."""
    if not stamps:
        return 0
    m = re.fullmatch(r"(\d+)(d|mo|y)", (period or "").lower())
    if not m:
        return 0
    n, unit = int(m.group(1)), m.group(2)
    if unit == "d":
        days = sorted({s.date() for s in stamps})
        if len(days) <= n:
            return 0
        first = days[-n]
        return next(i for i, s in enumerate(stamps) if s.date() >= first)
    cutoff = stamps[-1] - pd.DateOffset(months=n * (12 if unit == "y" else 1))
    return next((i for i, s in enumerate(stamps) if s >= cutoff), 0)


# The feed's hour bars start at the open, so a US session's run 9:30 to 10:30,
# 10:30 to 11:30 and on: the bar a tooltip calls 12:30 covers 12:30 to 1:30,
# half an hour off every gridline on a clock axis. Its half-hour bars do start
# on the clock (measured on NVDA: 9:30, 10:00, 10:30 ... 15:30), so the 1h rung
# is built from those instead: 9:30 to 10:00 on its own, then 10:00 to 11:00
# through 3:00 to 4:00. Seven bars a session either way, so a window holds as
# many as before. Half-hour bars go back 60 days (30m over 3mo is refused), so
# a longer window keeps the feed's own hours for the sessions before that,
# which are the only hourly bars there are for them.
HALF_HOUR_DAYS = 60


def clock_hours(frame: pd.DataFrame) -> pd.DataFrame:
    """Half-hour bars combined into clock hours, never across a session edge.

    A bar that starts at the open or the close begins its own hour, so 9:00
    pre-market and 9:30 regular trade are two bars, as they were on the feed's
    own hours. Where the session opens is the feed's own metadata for an
    extended-hours frame; for a regular one, the minute each day's first bar
    starts, which is 9:30 for a US stock and midnight for a coin, whose hours
    then fall on the clock with nothing to split. An open, high or low missing
    from either half is missing from the hour, as the chart leaves out a
    candle it has no value for rather than drawing a guessed one."""
    if frame is None or frame.empty:
        return frame
    idx = frame.index
    minutes = pd.Series(idx.hour * 60 + idx.minute, index=idx)
    if frame.attrs.get("has_prepost"):
        edges = list(frame.attrs.get("regular_minutes") or (570, 960))
    else:
        edges = [int(minutes.groupby(idx.date).min().mode().iloc[0])]
    start = (minutes // 60) * 60
    for edge in edges:
        start = start.mask((start < edge) & (minutes >= edge), edge)
    keys = idx - pd.to_timedelta((minutes - start).to_numpy(), unit="m")
    groups = frame.groupby(keys, sort=True)
    gaps = frame.isna().groupby(keys, sort=True).any()
    out = pd.DataFrame({"Close": groups["Close"].last()})
    if "Open" in frame:
        out["Open"] = groups["Open"].apply(lambda s: s.iloc[0])
    if "High" in frame:
        out["High"] = groups["High"].max().mask(gaps["High"])
    if "Low" in frame:
        out["Low"] = groups["Low"].min().mask(gaps["Low"])
    if "Adj Close" in frame:
        out["Adj Close"] = groups["Adj Close"].last()
    for col in ("Volume", "Dividends", "Stock Splits"):
        if col in frame:
            out[col] = groups[col].sum(min_count=1)
    out = out[[c for c in frame.columns if c in out]]
    out.index.name = idx.name
    out.attrs.update(frame.attrs)
    return out


def intraday_bars(symbol: str, spec: Dict[str, Any]) -> pd.DataFrame:
    """A size's bars, as the chart, its studies and its trend lines all read
    them: the feed's own for every size but 1h, which is on clock hours."""
    period, interval, prepost = spec["period"], spec["interval"], spec["prepost"]

    def feed(p: str, i: str) -> pd.DataFrame:
        return YF_PROVIDER.intraday_history(symbol, period=p, interval=i, prepost=prepost)

    if interval != "60m":
        return feed(period, interval)
    m = re.fullmatch(r"(\d+)(d|mo|y)", (period or "").lower())
    days = int(m.group(1)) * {"d": 1, "mo": 31, "y": 366}[m.group(2)] if m else 10 ** 6
    halves = feed(period if days <= HALF_HOUR_DAYS else "{}d".format(HALF_HOUR_DAYS), "30m")
    if halves is None or halves.empty:
        return feed(period, interval)
    hours = clock_hours(halves)
    if days <= HALF_HOUR_DAYS:
        return hours
    older = feed(period, interval)
    if older is None or older.empty:
        return hours
    older = older[older.index.date < hours.index[0].date()]
    out = pd.concat([older, hours])
    out.attrs.update({**older.attrs, **hours.attrs})
    return out


@app.get("/api/sparklines")
async def sparklines(symbols: str = Query("", description="Up to 30 symbols, comma separated")) -> Dict[str, Any]:
    """Home's ticker rows' lines in one request (Pass 2): five-minute closes since the open in session, else the last
    30 daily closes, through the intraday source app/sparklines.py chooses, so a licensed feed slots in there."""
    from . import sparklines as sparklines_mod
    want = [s.strip().upper() for s in (symbols or "").split(",") if s.strip()]
    want = [s for s in dict.fromkeys(want) if re.fullmatch(r"[A-Z0-9.^=\-]{1,12}", s)][:sparklines_mod.MAX_SYMBOLS]
    if not want:
        raise HTTPException(status_code=422, detail="Name at least one symbol.")

    def build() -> Dict[str, Any]:
        src = sparklines_mod.source(YF_PROVIDER)
        prev: Dict[str, Optional[float]] = {}
        for s in want:
            try:
                q = YF_PROVIDER.quote(s) or {}
                prev[s] = q.get("previous_close")
            except Exception:                                # noqa: BLE001 - the row draws without its direction
                prev[s] = None
        return sparklines_mod.build(src, want, session_mod.state(), prev)
    return await _run(build)


@app.get("/api/intraday/{ticker}")
async def intraday(ticker: str, range: str = Query("1d"),
                   window: str = Query("", description="One of the size's windows"),
                   session: str = Query("", description="regular, the default, or extended")) -> Dict[str, Any]:
    """Intraday bars for the short-range chart pills.

    Separate from /api/ticker deliberately. That payload is daily bars and the
    whole analysis built on them; intraday is only wanted when the reader picks
    1D or 5D, and fetching it on every ticker load would be a request per view
    that most readers never look at.

    The regular session unless `session` is "extended". Pre- and post-market
    prints come from thin books, and spliced into the same line as regular-hours
    trade they draw gaps and spikes that look like price action and are not, so
    they are the reader's choice rather than the default, and each one is
    marked in `extended` for the chart to shade.

    A `window` longer than the size's own is history to pan back through: the
    chart opens on the size's own window, which starts at `view_from`, and the
    levels, zones, Fibonacci grid and change are computed over that window, as
    they were when it was all that came back.
    """
    spec = intraday_spec(range, window, session)
    if not spec:
        known = INTRADAY_SPECS.get((range or "").lower())
        if known:
            return {"available": False,
                    "reason": "{} bars are offered over {}, not {!r}.".format(
                        known["interval"], ", ".join(known.get("windows") or [known["period"]]),
                        window)}
        return {"available": False,
                "reason": "Unknown range {!r}. Expected one of: {}.".format(
                    range, ", ".join(sorted(INTRADAY_SPECS)))}

    def build() -> Dict[str, Any]:
        symbol = ticker.upper().strip()
        frame = intraday_bars(symbol, spec)
        if frame is None or frame.empty:
            return {"available": False, "ticker": symbol, "range": range,
                    "reason": ("No intraday bars came back. Free intraday history is "
                               "thin outside regular hours and absent for many symbols.")}

        # Open, high and low beside the close. This sent closes only, so every
        # rung under a day could draw nothing but a line and the Candles button
        # was disabled on all eight of them. The feed has always carried all
        # four: measured on PLTR, every rung from 1m to 4h came back with no
        # missing open, high or low and no bar whose high sat under its body.
        # A missing value is sent as null rather than guessed, and the chart
        # leaves that one candle out.
        opens, highs, lows, closes, times, volumes = [], [], [], [], [], []
        stamps: List[Any] = []

        def _price(value):
            return None if value is None or value != value else round(float(value), 4)

        for stamp, row in frame.iterrows():
            close = row.get("Close")
            if close is None or close != close:
                continue
            closes.append(round(float(close), 4))
            stamps.append(stamp)
            opens.append(_price(row.get("Open")))
            highs.append(_price(row.get("High")))
            lows.append(_price(row.get("Low")))
            times.append(stamp.isoformat())
            vol = row.get("Volume")
            volumes.append(None if vol is None or vol != vol else float(vol))

        if not closes:
            return {"available": False, "ticker": symbol, "range": range,
                    "reason": "Intraday bars came back with no usable closes."}

        # Fibonacci from these bars, not the daily ones. The daily grid is
        # anchored to a swing across months, which sits off the edge of a chart
        # of one session, so the Fibs button drew nothing on any rung under a
        # day. Same two functions as the daily grid, over the whole window the
        # chart shows, so the levels hang off the high and low on screen. The
        # leg runs from the earlier extreme to the later one: a high after the
        # low is an up leg, whose retracements sit under price as support.
        # That is the rule find_swing_points' own docstring states; the daily
        # grid takes its direction from the composite bias instead, which is
        # not computed on intraday bars.
        # The size's own window, which the chart opens on. The overlays below
        # are computed over it, so a longer history behind it moves none of them.
        view_from = intraday_view_start(stamps, spec["view"])
        view = frame[frame.index >= stamps[view_from]] if view_from else frame
        swing_rows = view.dropna(subset=["High", "Low", "Close"])
        fib: Dict[str, Any] = {}
        if len(swing_rows) >= 2:
            swing = technicals.find_swing_points(swing_rows, lookback=len(swing_rows))
            if swing:
                fib = technicals.fib_levels(
                    swing, "bullish" if swing.get("high_is_recent") else "bearish",
                    closes[-1])

        # Support and resistance, the band width, and supply and demand, from
        # these bars as the daily payload has them from daily ones: the same
        # three functions. Every one was switched off under a day because the
        # only copies were daily, and a daily shelf months away is off the edge
        # of a session's chart. Measured on PLTR at every rung: 1-3ms for the
        # levels, about 10ms for the zones, so they come with the bars rather
        # than needing a request of their own. Trend lines take 30-280ms and are
        # fetched on demand, as they are on daily bars.
        levels: List[Dict[str, Any]] = []
        atr14 = None
        zones: Dict[str, Any] = {}
        if len(swing_rows) >= 30:
            try:
                levels = technicals.support_resistance_levels(swing_rows, closes[-1]) or []
                atr_v = technicals.atr(swing_rows).iloc[-1]
                atr14 = round(float(atr_v), 4) if atr_v == atr_v else None
                zones = patterns_mod.analyse(swing_rows, spot=closes[-1]) or {}
            except Exception as exc:                          # noqa: BLE001
                # Optional overlays on bars that are already here: a failure
                # costs the levels, never the chart.
                logging.getLogger("uvicorn.error").info(
                    "intraday levels for %s failed: %s", symbol, exc)

        # The reference for a percentage change is the first bar of the window,
        # not the previous daily close — the chart shows this window, so the
        # number under it has to describe the same thing.
        first, last = closes[view_from], closes[-1]

        # The bars outside the regular session, for the chart to shade. Only
        # where the symbol has a pre- and post-market at all (the feed says so):
        # a future or a coin trades round the clock, and asking for extended
        # hours there changes nothing, so nothing is marked. The feed splits a
        # bar at each session edge (an hour bar at 9:00 and another at 9:30), so
        # where a bar starts says which session it is.
        extended: List[bool] = []
        if spec["prepost"] and frame.attrs.get("has_prepost"):
            opens_at, closes_at = frame.attrs.get("regular_minutes") or (570, 960)
            extended = [not (opens_at <= s.hour * 60 + s.minute < closes_at) for s in stamps]
        return {
            "available": True,
            "ticker": symbol,
            "range": range,
            "interval": spec["interval"],
            "window": spec["period"],
            "view_from": view_from,
            "session": "extended" if spec["prepost"] else "regular",
            "extended": extended,
            "times": times,
            "opens": opens,
            "highs": highs,
            "lows": lows,
            "closes": closes,
            "volumes": volumes,
            "fibonacci": fib,
            "support_resistance": levels,
            "atr14": atr14,
            "patterns": zones,
            "bars": len(closes),
            "first": first,
            "last": last,
            "change_pct": round((last / first - 1.0) * 100.0, 3) if first else None,
            "session_note": (
                ("Regular and extended session bars at {} resolution. Pre- and "
                 "post-market prints trade on thin books, so they are shaded apart "
                 "from the regular session's." if extended else
                 "Extended hours at {} resolution. This symbol has no pre- or "
                 "post-market session, so every bar is the session's.").format(spec["interval"])
                if spec["prepost"] else
                "Regular session bars only, at {} resolution. Pre- and post-market "
                "prints are excluded: they trade on thin books, and splicing them "
                "into the same line draws gaps that look like price action and are "
                "not.".format(spec["interval"])
            ),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    return await _run(build)


@app.get("/api/sectors/board")
async def sector_board_panel() -> Dict[str, Any]:
    """Each SPDR sector against its prior-session high and low, plus rotation."""
    def build() -> Dict[str, Any]:
        out = sector_board_mod.build(YF_PROVIDER)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/indices/board")
async def index_board_panel() -> Dict[str, Any]:
    """The major index ETFs against their prior-session high and low."""
    def build() -> Dict[str, Any]:
        out = sector_board_mod.build(YF_PROVIDER, sector_board_mod.INDEX_ETFS)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/trends/board")
async def trends_board_panel() -> Dict[str, Any]:
    """Home's index and sector cards: the two boards above, read together."""
    def build() -> Dict[str, Any]:
        try:
            out = sector_board_mod.trends(YF_PROVIDER)
        except Exception as exc:                                # noqa: BLE001
            # The block says what is missing rather than taking Home with it.
            logging.getLogger("uvicorn.error").warning("trend board unavailable: %s", exc)
            out = {"available": False,
                   "reason": "The trend board could not be built: {}".format(type(exc).__name__)}
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/sectors/{symbol}/read")
async def sector_read(symbol: str) -> Dict[str, Any]:
    """A written read on one sector or index ETF.

    Separate endpoint and separate request from the board itself. The board is
    eleven rows of arithmetic and renders instantly; this is a paid model call
    for one row the reader actually clicked. Fetching fifteen of these to fill a
    table nobody has opened would be a bill for nothing.
    """
    def build() -> Dict[str, Any]:
        sym = symbol.upper().strip()
        facts = sector_board_mod.detail(YF_PROVIDER, sym)
        if not facts.get("available"):
            return {"available": False, "reason": facts.get("reason", "No data for this symbol.")}
        read = ai.write_sector_read(sym, facts)
        # write_sector_read now explains its own failures, so this no longer has
        # to guess between "not configured" and a shrug. The old branch here
        # could only tell those two apart and reported everything else as "could
        # not be written on this attempt", which hid the usual cause: the
        # account being out of credit, which is both actionable and already
        # spelled out by ai._human_error.
        if not read or read.get("available") is not True:
            return {"available": False, "symbol": sym,
                    "summary": (facts.get("row") or {}).get("summary"),
                    "reason": ((read or {}).get("reason")
                               or "The read could not be written on this attempt.")}
        read["row"] = facts.get("row")
        read["generated_at"] = datetime.now(timezone.utc).isoformat()
        return read
    return await _run(build)


@app.get("/api/sentiment")
async def sentiment_panel() -> Dict[str, Any]:
    """The fear-and-greed reading, with its own recomputed history."""
    def build() -> Dict[str, Any]:
        out = sentiment_mod.build(YF_PROVIDER)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


# Keyed on the status `_write_guard` chose, as `_READ_GUARD_COPY` is: the rule
# is that function's and only the wording is this route's. The guard's own
# sentences are about changing the ledger, and whoever sent `force` asked for a
# new weekly update.
_WEEKLY_FORCE_COPY = {
    401: "Forcing a rewrite replaces the weekly update for every reader and pays "
         "for a new one, so it needs the write token. Reading it stays open to "
         "everyone without force=true.",
    403: "That request did not look like it came from this page. A signed-in "
         "session needs the page's CSRF header to force a rewrite; the write "
         "token in a header works from anywhere.",
    503: "Forcing a rewrite is for the operator, and this deployment has no "
         "OPTIC_WRITE_TOKEN set to tell who that is. Set one in the platform's "
         "variables. Reading the update stays open to everyone without force=true.",
}


@app.get("/api/weekly")
async def weekly_update(request: Request, force: bool = False, cached: bool = False) -> Dict[str, Any]:
    """The weekly market update, generated once per ISO week.

    Same economics as the morning note: one model call a week shared by every
    reader, not one per page view. That is the only reason a piece this long is
    affordable to publish at all. Kept in `app/weekly_store.py` so a deploy does
    not write it again; `force` is the one way to replace it, and it is the
    operator's alone. Reading stays open to everyone, the week's first write
    included, because that write is a reader's plain load.

    Since 2026-12-02 that plain load is a signed-in reader's. A signed-out
    visitor reads what is kept with `cached=true`, which never writes (the page
    asks that way), and is refused 401 on a plain load, which can start the
    week's write. `force` keeps its own refusal below.
    """
    if not cached and not force:
        _signed_in_or_operator(request)

    def build() -> Dict[str, Any]:
        # On a copy that cannot write it, the live site's, which is the same
        # update every reader gets. `force` only skips this copy's cache: it is
        # never passed on, so nobody here can make the live site write again.
        key = weekly_mod.week_key()
        if cached and not force:
            # What is kept for this week, if anything; never a write. The
            # rebuilt frontend asks with this so opening a page spends nothing.
            kept = weekly_store.load(key)
            if kept and kept.get("headline"):
                return {**kept, "available": True, "week_key": key, "cached": True}
            # No mirror either: a request to the live site can make it write.
            return {"available": False, "week_key": key, "not_written": True,
                    "reason": "This week's update has not been written yet."}
        if live_mirror.active():
            # `cached=true`: the live site now refuses a signed-out plain load (2026-12-02), and a copy
            # reads what it has kept, which is all this ever asked of it.
            got = live_mirror.fetch("/api/weekly", {"cached": "true"}, fresh=force)
            if got is not None:
                return got
            # Unreachable, and this copy cannot write one either: say both,
            # rather than attempt a write that is certain to be refused.
            if not ai.key_usable():
                return {"available": False, "week_key": key,
                        "mirror_failed": {"from": live_mirror.LIVE_URL},
                        "reason": ("The live site's weekly update could not be fetched, "
                                   "and this copy's Anthropic key cannot write one. "
                                   "It is fetched again on the next load.")}
        # `force` pays for a new piece, up to 6,000 output tokens and about 56
        # seconds (measured 2026-09-28), and hands it to every reader in place
        # of the one they had, the churn `app/weekly_store.py` exists to stop.
        # Open, any visitor could do both. The guard sits here rather than
        # first because a copy showing the live site's update has answered
        # above, and there `force` wrote nothing and spent nothing.
        #
        # Refused rather than ignored. Serving the kept piece instead would
        # answer an operator who forgot the token with a 200 and an unchanged
        # headline, which reads as a rewrite that happened or failed quietly.
        # No reader loses anything by it: the page never sends `force`.
        #
        # The admin branch's CSRF check matters more here than on the POSTs.
        # SameSite=Lax sends the owner's cookie on a link followed from another
        # site, so on this GET that header is all that stops the link.
        if force:
            try:
                _write_guard(request)
            except HTTPException as exc:
                raise HTTPException(status_code=exc.status_code,
                                    detail=_WEEKLY_FORCE_COPY.get(exc.status_code, exc.detail))
        facts = weekly_mod.gather(YF_PROVIDER)
        update = ai.write_weekly_update(key, facts, force=force)
        # See the earnings brief above: a failure is now a truthy dict.
        if not update or update.get("available") is not True:
            return {"available": False, "week_key": key,
                    "reason": ("The assistant is not configured, so there is no weekly "
                               "update."
                               if ai.available().get("enabled") is not True else
                               (update or {}).get("reason")
                               or "The weekly update could not be written on this attempt.")}
        update["facts"] = {
            "earnings": facts.get("earnings"),
            "spy": facts.get("spy"),
            "sectors": facts.get("sectors"),
        }
        update["generated_at"] = datetime.now(timezone.utc).isoformat()
        return update
    return await _run(build)


_ISO_DAY = r"^\d{4}-\d{2}-\d{2}$"


@app.get("/api/congress")
async def congress_trades(
    ticker: Optional[str] = Query(None, description="Filter to one symbol"),
    limit: int = Query(60, ge=1, le=300),
    member: Optional[str] = Query(
        None, max_length=80,
        description="Case-insensitive substring of the filer's name"),
    side: Optional[str] = Query(
        None, pattern="^(buy|sell|other)$",
        description="buy, sell, or other (exchanges and similar)"),
    since: Optional[str] = Query(None, pattern=_ISO_DAY,
                                 description="Earliest trade date, YYYY-MM-DD"),
    until: Optional[str] = Query(None, pattern=_ISO_DAY,
                                 description="Latest trade date, YYYY-MM-DD"),
    activity_days: int = Query(30, ge=1, le=180,
                               description="Width of the per-day activity series"),
) -> Dict[str, Any]:
    """Stock trades disclosed by members of the House under the STOCK Act.

    Free and public: the Clerk of the House publishes both the index and the
    filings, so there is no key here and no vendor in the path.

    The refresh is bounded. 400 filings a year is a backlog to fill a batch at
    a time rather than a burst to fire at a government file server, and the
    server fills it itself (_congress_loop), so a stale read here re-reads the
    index and what is on disk and downloads nothing: a reader does not wait on
    the Clerk's server. `filings_parsed` against `filings_known` says how much
    of the record is read.
    """
    if congress_mod.stale():
        await _run(congress_mod.refresh, None, 0 if CONGRESS_BACKFILL else None)
    # Filtering happens here, not in the browser. The archive is thousands of
    # rows and the page shows sixty, so a client filter would mean shipping
    # everything in order to narrow it -- and the counts, the per-day series
    # and the ranking all have to describe the filtered set, which means
    # whatever computes them has to see all of it.
    out = congress_mod.summary(
        ticker=ticker, limit=limit, member=member, side=side,
        since=since, until=until, activity_days=activity_days)
    if ticker and out.get("available") and out.get("trades"):
        await _run(_congress_closes, ticker.strip().upper(), out["trades"])
    return out


def _congress_closes(sym: str, trades: List[Dict[str, Any]]) -> None:
    """The stock's close on each trade's date, for one symbol's disclosures.

    A filing reports a dollar band, never a price, so the owner's "include the
    price bought and sold at" can only be answered with the market's close that
    day, and the field says that is what it is. On a day with no session (a
    weekend trade) it is the last close before it, dated; past the two years of
    bars the ticker payload already caches, there is none."""
    try:
        df = YF_PROVIDER.history(sym, period="2y", interval="1d")
    except Exception:
        return
    if df is None or df.empty:
        return
    days = [d.strftime("%Y-%m-%d") for d in df.index]
    closes = [float(v) for v in df["Close"]]
    for t in trades:
        iso = t.get("traded_iso")
        if not iso or t.get("date_suspect"):    # a mistyped trade date would price the wrong day
            continue
        k = bisect.bisect_right(days, iso) - 1
        if k < 0:
            continue
        t["close"] = round(closes[k], 2)
        t["close_date"] = days[k]


# One company's events in one list (owner's Handoff 9, 2026-11-03): app/timeline.py merges what the Dossier already
# reads. The House archive is refreshed exactly as /api/congress refreshes it, so both say the same thing.
def _timeline_congress_refresh() -> Any:
    return congress_mod.refresh(None, 0 if CONGRESS_BACKFILL else None)


@app.get("/api/timeline/{ticker}")
async def company_timeline(
    ticker: str,
    days: int = Query(timeline_mod.DEFAULT_DAYS, description="The period: 30, 90 or 365 days"),
    kind: str = Query("all", alias="type", description="all, or one of news, earnings, insiders, congress, "
                                                       "analysts, filings"),
    page: int = Query(1, ge=1, le=1000),
    per: int = Query(timeline_mod.PER_PAGE, ge=1, le=timeline_mod.MAX_PER),
    fresh: bool = Query(False, description="Build again rather than reuse the last build (Try again)"),
) -> Dict[str, Any]:
    """News, earnings, insider trades, congressional trades, analyst actions and SEC filings for one company, newest
    first, one page at a time. Every entry says what its date is and where it came from; every source says whether
    it answered, so a source that failed is a note beside the rest, never a silent gap. Reads the feeds the Dossier
    already reads: no new feed, no model, nothing stored."""
    sym = ticker.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    if days not in timeline_mod.PERIODS:
        raise HTTPException(status_code=422, detail="days must be 30, 90 or 365.")
    if kind != "all" and kind not in timeline_mod.TYPES:
        raise HTTPException(status_code=422, detail="type must be all or one of " + ", ".join(timeline_mod.TYPES))
    built = await _run(timeline_mod.cached, YF_PROVIDER, sym, days, force=fresh,
                       congress_refresh=_timeline_congress_refresh)
    return timeline_mod.page(built, kind, page, per)


@app.get("/api/catalysts")
async def catalyst_library(
    q: str = Query("", description="Free-text search"),
    status: str = Query("relevant"),
    category: str = Query(""),
    sector: str = Query(""),
    theme: str = Query(""),
    limit: int = Query(60, ge=1, le=200),
    fresh: bool = Query(False, description="Skip this copy's cache of the live library"),
) -> Dict[str, Any]:
    """Search the stored catalyst library. Stores nothing and spends nothing.

    A search for one symbol EDGAR lists is a search for that company: its own
    catalysts are read fresh (catalysts.ticker_catalysts) and come back beside
    the library's catalysts that link it or reach its sector.

    A local copy that cannot write its own (see live_mirror) answers with the
    live site's library, and says so. If the live site cannot be reached it
    falls back to its own store, and says that too.
    """
    def build() -> Dict[str, Any]:
        mirroring = catalysts_mod.mirrored()
        if mirroring:
            got = live_mirror.fetch("/api/catalysts", {
                "q": q, "status": status, "category": category, "sector": sector,
                "theme": theme, "limit": limit}, fresh=fresh)
            if got is not None:
                return got
        sym = catalysts_mod.ticker_query(q)
        if sym:
            company = catalysts_mod.ticker_catalysts(YF_PROVIDER, sym)
            out = catalysts_mod.search(status=status, category=category, sector=sector,
                                       theme=theme, limit=limit, ticker=sym,
                                       ticker_sector=company.get("sector") or "")
            out["ticker"] = catalysts_mod.ticker_view(company, out.get("catalysts") or [],
                                                      category)
        else:
            out = catalysts_mod.search(query=q, status=status, category=category,
                                       sector=sector, theme=theme, limit=limit)
        if mirroring:
            out["mirror_failed"] = {"from": live_mirror.LIVE_URL}
        return out
    return await _run(build)


@app.post("/api/catalysts/refresh")
async def catalyst_refresh(request: Request,
                           hours: int = Query(168, ge=24, le=720)) -> Dict[str, Any]:
    """Scan recent stories for new catalysts.

    A POST and a separate endpoint from the search above, deliberately: this one
    writes to the store, and under CATALYST_READER=model spends money, and
    neither should happen because somebody opened a tab. The library does not
    wait on it: the catalyst loop below scans on a schedule whether or not
    anyone presses this.

    Signed-in accounts only, one at a time, and for anyone but the owner or
    the write token spaced from the library's last scan and over the default
    window. See public_catalyst_every_s.
    """
    operator = _signed_in_or_operator(request)
    # A copy showing the live library has nothing to scan with, and its own
    # store is not what the page shows. The button is not drawn in that case;
    # this is for a page that was open before the key stopped working.
    if catalysts_mod.mirrored():
        return {"available": False, "mirror": {"from": live_mirror.LIVE_URL},
                "reason": live_mirror.why() + " The live library rescans itself "
                          "on its own schedule."}
    if _CATALYST_REFRESH_LOCK.locked():
        raise HTTPException(status_code=409,
                            detail="A catalyst scan is already running. It fills in here when it finishes.")
    if not operator:
        hours = 168
        since = catalysts_mod.seconds_since_last_scan()
        wait = _wait_left(since, public_catalyst_every_s())
        if wait:
            raise _cooldown_refusal("The last catalyst scan", since, wait)

    def build() -> Dict[str, Any]:
        out = catalysts_mod.refresh(hours=hours, trigger="manual")
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    async with _CATALYST_REFRESH_LOCK:
        return await _run(build)


# Two presses of Scan for new catalysts at once would each read the news and
# write the same rows. The second is told the first is running instead.
_CATALYST_REFRESH_LOCK = asyncio.Lock()


@app.get("/api/catalyst-mode")
async def catalyst_mode(cached: bool = False) -> Dict[str, Any]:
    """The release currently moving the tape, its cross-asset reaction, and a read.

    `cached` returns the facts (free) and a written read only if one is already
    kept; it never writes one, so the rebuilt frontend can show the panel on
    load and offer the read on request."""
    def build() -> Dict[str, Any]:
        facts = catalyst_live_mod.build(YF_PROVIDER)
        if not facts.get("available"):
            return facts
        key = (facts.get("release") or {}).get("url") or (facts.get("release") or {}).get("title") or "-"
        read = ai.kept_catalyst_read(key) if cached else ai.write_catalyst_read(key, facts)
        if cached and not read:
            facts["read"] = {"available": False, "on_request": True}
            facts["generated_at"] = datetime.now(timezone.utc).isoformat()
            return facts
        facts["read"] = read or {"available": False}
        facts["generated_at"] = datetime.now(timezone.utc).isoformat()
        return facts
    return await _run(build)


_EVAL_CACHE: Dict[str, Any] = {}
EVAL_SAMPLE = int(os.environ.get("EVAL_SAMPLE", "220"))


@app.get("/api/evaluate")
async def evaluate_signal(force: bool = False) -> Dict[str, Any]:
    """Measure whether the screen's score predicts anything, against controls.

    Cached in memory: the run replays the scoring function across the sample at
    every evaluation date, and the answer only changes when the price history
    does. It is also the one endpoint here whose output may be unflattering, so
    it must not be quietly skipped when it is.
    """
    def build() -> Dict[str, Any]:
        import random as _random
        if _EVAL_CACHE and not force:
            return _EVAL_CACHE["result"]
        ranking = _cached_ranking()
        job = _ensure_ranking(ranking)
        rows = (ranking or {}).get("ranked") or []
        if not rows:
            return {"available": False, "building": job,
                    "reason": (_building_reason(job) if job else
                               _unbuilt_reason() or "The universe ranking has not been built yet.")}
        symbols = [r.get("symbol") for r in rows if r.get("symbol")]
        # A fixed seed so the sample — and therefore the measurement — is
        # reproducible. A result that changes every refresh cannot be argued with.
        _random.Random(11).shuffle(symbols)
        out = evaluate_mod.with_controls(YF_PROVIDER, symbols[:EVAL_SAMPLE])
        out["sample_size"] = min(EVAL_SAMPLE, len(symbols))
        out["universe_total"] = len(symbols)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        _EVAL_CACHE["result"] = out
        return out
    return await _run(build)


@app.get("/api/dispersion")
async def dispersion_panel() -> Dict[str, Any]:
    """The average stock's implied vol against the index's (Cboe VIXEQ, VIX,
    COR1M, DSPX), with what the gap has and has not preceded."""
    def build() -> Dict[str, Any]:
        out = dispersion_mod.build(YF_PROVIDER)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/implied-correlation")
async def implied_correlation() -> Dict[str, Any]:
    """Index implied vol against its own components — the dispersion read."""
    def build() -> Dict[str, Any]:
        out = correlation_mod.build(PROVIDER)
        out["expiries"] = expiries_mod.context()
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/portfolio-risk")
async def portfolio_risk_panel(
    book: Optional[str] = Query(None, description="Which book to assess"),
) -> Dict[str, Any]:
    """Concentration and correlation across the open paper book."""
    def build() -> Dict[str, Any]:
        try:
            state = paper.state(60, None, book if book in paper.BOOK_IDS else paper.DEFAULT_BOOK)
        except Exception as exc:
            return {"available": False, "reason": "Tracker unavailable: {}".format(public_errors.public(exc))}
        positions = (state or {}).get("open") or []
        out = portfolio_risk_mod.build(YF_PROVIDER, positions)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


# ------------------------------------------------ portfolio scenarios (roadmap stage 6)
SCENARIO_MAX_NAMES = 25


def _scenario_market(symbols: List[str]) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """What the scenarios need from the market, for the Optic Portfolio books and a linked brokerage alike:
    two years of closes (betas, correlation, past report moves), the regular-session price the option marks
    belong with, and the next report inside the window with this stock's own typical report-day move."""
    syms = sorted({str(s).upper() for s in symbols if s})[:SCENARIO_MAX_NAMES]
    frames = YF_PROVIDER.batch_history(sorted(set(syms) | {"SPY"}), period="2y", interval="1d") or {}
    closes = {s: f["Close"].dropna() for s, f in frames.items() if f is not None and not getattr(f, "empty", True)}
    try:
        quotes = YF_PROVIDER.session_quotes(syms) or {}
    except Exception:                                           # noqa: BLE001
        quotes = {}
    spots: Dict[str, Dict[str, Any]] = {}
    for s in syms:
        q = quotes.get(s) or {}
        if q.get("price"):
            spots[s] = {"price": q["price"], "as_of": q.get("regular_market_time")}
        elif s in closes and len(closes[s]):
            d = pd.Timestamp(closes[s].index[-1]).date()
            spots[s] = {"price": float(closes[s].iloc[-1]), "as_of": session_mod.regular_close(d) or None}
    today = datetime.now(session_mod.ET).date()
    earnings: Dict[str, Dict[str, Any]] = {}
    for s in syms:
        try:
            when = YF_PROVIDER.earnings_date(s)
        except Exception:                                       # noqa: BLE001
            when = None
        if not when:
            continue
        try:
            ahead = (datetime.fromisoformat(str(when)[:10]).date() - today).days
        except ValueError:
            continue
        if not 0 <= ahead <= scenarios_mod.EARNINGS_WINDOW_DAYS:
            continue
        try:
            hist = YF_PROVIDER.earnings_history(s, limit=12) or []
        except Exception:                                       # noqa: BLE001
            hist = []
        past = [h for h in hist if h.get("date") and h["date"] < today.isoformat()]
        mv = scenarios_mod.report_move(closes.get(s), [h["date"] for h in past],
                                       [h["date"] for h in past if h.get("timing") == "before_open"])
        earnings[s] = {"date": str(when)[:10], **(mv or {})}
    return closes, spots, earnings


def _paper_scenario_legs(positions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for p in positions or []:
        opt = p.get("instrument") == "option"
        sign = -1.0 if str(p.get("direction") or "long").lower() in ("short", "sell") else 1.0
        out.append({"symbol": p.get("ticker"), "kind": "option" if opt else "stock", "qty": sign * float(p.get("qty") or 0),
                    "price": p.get("mark_price") if p.get("mark_price") is not None else p.get("entry_price"),
                    "price_as_of": p.get("marked_at") or p.get("entry_at"),
                    "price_basis": p.get("mark_source") or ("Optic's mark" if p.get("mark_price") is not None else "entry price"),
                    "option_type": p.get("option_type"), "strike": p.get("strike"), "expiry": p.get("expiry"),
                    # the paper ledger opens standard contracts only (paper._pnl prices them at 100 shares)
                    "multiplier": 100.0 if opt else None, "spot": p.get("mark_spot")})
    return out


@app.get("/api/portfolio-scenarios")
async def portfolio_scenarios(book: Optional[str] = Query(None, description="Which book")) -> Dict[str, Any]:
    """What the open paper book would be worth under each scenario, and its exposures, apart."""
    def build() -> Dict[str, Any]:
        try:
            state = paper.state(60, None, book if book in paper.BOOK_IDS else paper.DEFAULT_BOOK)
        except Exception as exc:                                # noqa: BLE001
            return {"available": False, "reason": "Tracker unavailable: {}".format(public_errors.public(exc))}
        legs = _paper_scenario_legs((state or {}).get("open") or [])
        if not legs:
            return {"available": False, "version": scenarios_mod.VERSION, "reason": "No open positions."}
        closes, spots, earnings = _scenario_market([l["symbol"] for l in legs])
        sectors = {}
        for s in {str(l["symbol"]).upper() for l in legs}:
            try:
                sectors[s] = (YF_PROVIDER.profile(s) or {}).get("sector")
            except Exception:                                   # noqa: BLE001
                pass
        rate = (rates_mod.risk_free(YF_PROVIDER) or {}).get("rate")
        return scenarios_mod.build(legs, spots, closes, rate, earnings=earnings, sectors=sectors,
                                   source="Optic Portfolio's paper book, at Optic's marks")
    return await _run(build)


# ------------------------------------------------ learning replays (roadmap stage 7)
from . import replays as replays_mod


@app.get("/api/replays")
async def replays_library() -> Dict[str, Any]:
    """The replay library: what each one asks, never how it turned out."""
    return replays_mod.library()


@app.get("/api/replays/{rid}")
async def replay_step(rid: str, at: int = Query(-replays_mod.LEAD, description="Sessions from the decision")) -> Dict[str, Any]:
    """One replay at one session: the bars up to it and nothing after."""
    def build() -> Dict[str, Any]:
        try:
            return replays_mod.step(YF_PROVIDER, rid, at)
        except KeyError:
            raise HTTPException(status_code=404, detail="No replay called {}.".format(rid))
        except LookupError as exc:
            raise HTTPException(status_code=503, detail=public_errors.public(exc, 300))
    return await _run(build)


def _cached_ranking() -> Optional[Dict[str, Any]]:
    """The screener's ranking as it sits on disk, or None.

    Reads through screen_mod.CACHE_PATH rather than rebuilding the path, so a
    change to TRACKER_DATA_DIR cannot silently point the scanners at a file the
    screener is not writing.
    """
    import json as _json                       # local: main.py has no json import
    try:
        with open(screen_mod.CACHE_PATH) as fh:
            blob = _json.load(fh)
    except (OSError, ValueError):
        return None
    return (blob or {}).get("ranking") or None


# ------------------------------------------------ the ranking, on request
#
# The tracker's scheduled scan was the only thing that built the ranking every
# scanner page reads, and it runs on market days during the session. A ranking
# that was missing (a new volume, or a file a restart left half-written before
# the write became a rename) or more than a day old stayed that way until the
# next session, and every scan said "The universe ranking has not been built
# yet" to whoever asked. Asked for as "it should work whenever requested", so a
# scanner page that finds no ranking, or a stale one, starts one building in
# the background and says how far it has got, and the page fills in when it
# lands. One at a time, and not while the tracker's own scan is building one.
_RANKING_BUILD: Dict[str, Any] = {"running": False, "done": 0, "total": 0,
                                  "started_at": None, "failed_at": None, "error": None}
_RANKING_BUILD_LOCK = threading.Lock()
# After a failed build (the feed refusing, most likely), how long before a page
# may start another: a refusal answered by an immediate retry is a refusal
# again, and every scanner page would be asking.
RANKING_RETRY_S = 300.0


def _ranking_age_hours(ranking: Optional[Dict[str, Any]]) -> Optional[float]:
    at = (ranking or {}).get("ranked_at")
    try:
        return max(0.0, (time.time() - float(at)) / 3600.0) if at else None
    except (TypeError, ValueError):
        return None


def _build_ranking_in_background() -> None:
    try:
        wide = universe_mod.nasdaq_symbols()
        symbols = wide.get("symbols") or []
        _RANKING_BUILD["total"] = len(symbols)

        def progress(done: int, total: int) -> None:
            _RANKING_BUILD.update(done=done, total=total)

        # The jobs' lane, as the tracker's scan is: a reader loading a symbol
        # meanwhile does not queue behind three thousand downloads.
        with yf_provider_mod.background():
            screen_mod.run(YF_PROVIDER, symbols, progress=progress)
        _RANKING_BUILD.update(error=None, failed_at=None)
    except Exception as exc:  # noqa: BLE001 - reported on the page instead
        _RANKING_BUILD.update(error=public_errors.public(exc, 200), failed_at=time.time())
        logging.getLogger("uvicorn.error").warning("ranking build failed: %s", exc)
    finally:
        _RANKING_BUILD["running"] = False


def _spawn_ranking_build() -> None:
    """Run the build on a thread of its own, off the request's worker."""
    threading.Thread(target=_build_ranking_in_background,
                     name="ranking-build", daemon=True).start()


def _ensure_ranking(ranking: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Start the ranking building when it is missing or stale.

    Returns how far a build has got while one is running, whoever started it,
    and None otherwise, which is what a page reads as "nothing to wait for".
    """
    rows = (ranking or {}).get("ranked") or []
    age = _ranking_age_hours(ranking)
    wanted = not rows or (age is not None and age > scanners_mod.STALE_AFTER_HOURS)
    tracker = paper.progress()
    tracker_busy = bool(tracker.get("running"))
    failed = _RANKING_BUILD.get("failed_at")
    backing_off = bool(failed) and time.time() - failed < RANKING_RETRY_S
    if wanted and not tracker_busy and not screen_mod.building() and not backing_off:
        with _RANKING_BUILD_LOCK:
            if not _RANKING_BUILD["running"]:
                _RANKING_BUILD.update(running=True, done=0, total=0, started_at=time.time())
                _spawn_ranking_build()
    if _RANKING_BUILD["running"]:
        return {"done": int(_RANKING_BUILD.get("done") or 0),
                "total": int(_RANKING_BUILD.get("total") or 0)}
    if tracker_busy or screen_mod.building():
        return {"done": int(tracker.get("done") or 0), "total": int(tracker.get("total") or 0)}
    return None


def _building_reason(job: Dict[str, Any]) -> str:
    """What a scanner page says while the ranking it needs is being built."""
    done, total = int(job.get("done") or 0), int(job.get("total") or 0)
    counted = (" {:,} of {:,} symbols screened so far.".format(done, total)
               if total else "")
    return ("Building the universe ranking now." + counted + " The scans fill in by "
            "themselves when it finishes, usually within a few minutes.")


def _unbuilt_reason() -> Optional[str]:
    """What to say when there is no ranking and none is being built: the last
    attempt failed, and another starts once the retry wait is over."""
    err = _RANKING_BUILD.get("error")
    if not err:
        return None
    return ("The universe ranking could not be built just now: the data feed did not "
            "answer. Another attempt starts within five minutes of asking again.")


# The board, and when it was built. Same shape as _EW_CACHE below, for the same
# reason and on the same evidence.
_PRIORITY_CACHE: Dict[str, Any] = {}
PRIORITY_TTL = 600.0


@app.get("/api/priority")
async def priority_board(
    quick: bool = Query(False, description="Answer 'building' after a few seconds on a first build instead of waiting"),
) -> Dict[str, Any]:
    """Today's four-column triage board.

    Cached for ten minutes, because one of its four legs is an earnings scan.
    Timed cold, per leg: earnings 66.6s, events 3.9s, sectors 0.8s, movers
    0.01s -- and 0.02s for the whole build once the provider caches are warm.
    `_earnings` calls the same weekly scan `/api/earnings-week` does, and that
    endpoint's docstring already says it is "~150 provider calls and takes tens
    of seconds cold, which is far too slow for a tab a reader opens casually".
    This board is not a tab a reader opens casually -- it is on the landing
    page, above the fold. Measured on the live server before this: 42s.

    Ten minutes rather than the hour `/api/earnings-week` uses. The earnings
    and events legs move on the scale of days and would tolerate far more, but
    the sector column reads current price against the prior session's high and
    low, and that is the leg a reader could catch being wrong. It costs 0.8s to
    rebuild, so ten minutes is the price of not making anyone wait for the
    other 70.
    """
    def build() -> Dict[str, Any]:
        # In the jobs' lane whoever asked, a reader or the warm-up after a
        # deploy: its earnings leg is about a hundred and fifty requests, and a
        # reader loading a symbol meanwhile should not queue behind them.
        ranking = _cached_ranking()
        _ensure_ranking(ranking)                  # the movers column reads it too
        with yf_provider_mod.background():
            return priority_mod.build(YF_PROVIDER, scanners_mod, ranking)
    return await _served_while_rebuilt(
        "priority", _PRIORITY_CACHE, "board", PRIORITY_TTL, build,
        "Gathering this week's events and report dates. The first build scans about 150 companies and takes a minute or two.",
        quick=quick is True)   # called directly (the boot warm-up, tests), the default is FastAPI's Query object


# Boards no reader should wait on (owner, 2026-10-18: Home's first load waited
# 90 s on the earnings scan, measured cold). The last build is served at once,
# with its age, while a fresh one runs in the jobs' lane; it is kept on disk so
# a deploy starts from it rather than from nothing. Report dates move over days
# and the board's sector column says its own time, so an hour-old answer is not
# wrong; it is labelled with when it was built. A build from another New York
# day is never served: its rows say "today" and "past" as of the day it was
# built. With no usable build, a `quick` request (v2, which asks again by
# itself) answers "building" after BOARD_WAIT seconds; any other request
# (Classic, which keeps its answer for half an hour) waits for the build, as
# it always has.
_BOARD_DIR = os.path.join(os.path.dirname(screen_mod.CACHE_PATH), "boards")
_BOARD_BUSY: Dict[str, "asyncio.Task[Any]"] = {}
BOARD_WAIT = 6.0


def _board_read(key: str) -> Optional[Dict[str, Any]]:
    try:
        with open(os.path.join(_BOARD_DIR, key + ".json")) as fh:
            entry = json.load(fh)
        return entry if isinstance(entry, dict) and "at" in entry and "data" in entry else None
    except (OSError, ValueError):
        return None


def _board_write(key: str, entry: Dict[str, Any]) -> None:
    try:
        os.makedirs(_BOARD_DIR, exist_ok=True)
        tmp = os.path.join(_BOARD_DIR, key + ".json.tmp")
        with open(tmp, "w") as fh:
            json.dump(entry, fh)
        os.replace(tmp, os.path.join(_BOARD_DIR, key + ".json"))
    except OSError as exc:
        logging.getLogger("uvicorn.error").info("board %s not kept on disk: %s", key, exc)


def _same_market_day(at: float) -> bool:
    return (datetime.fromtimestamp(at, timezone.utc).astimezone(session_mod.ET).date()
            == datetime.now(timezone.utc).astimezone(session_mod.ET).date())


async def _served_while_rebuilt(key: str, cache: Dict[Any, Any], ckey: Any, ttl: float,
                                build: Callable[[], Dict[str, Any]], building: str, quick: bool = False,
                                usable: Callable[[float], bool] = _same_market_day) -> Dict[str, Any]:
    hit = cache.get(ckey)
    if hit is None:
        hit = await _run(_board_read, key)
        if hit is not None:
            cache[ckey] = hit
    if hit is not None and not usable(hit["at"]):
        hit = None
    now = time.time()
    if hit is not None and now - hit["at"] < ttl:
        return hit["data"]
    task = _BOARD_BUSY.get(key)
    if task is None or task.done():
        async def rebuild() -> None:
            _BACKGROUND_JOB.set(True)              # this task's own context: the jobs' lane
            try:
                data = await _run(build)
                entry = {"at": time.time(), "data": data}
                cache[ckey] = entry
                await _run(_board_write, key, entry)
            except Exception as exc:               # noqa: BLE001  the last build stays served
                logging.getLogger("uvicorn.error").info("board %s rebuild failed: %s", key, exc)
        task = asyncio.create_task(rebuild())
        _BOARD_BUSY[key] = task
    if hit is not None:
        return dict(hit["data"], served_stale=True, built_seconds_ago=round(now - hit["at"]))
    if not quick:
        await asyncio.shield(task)
    else:
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=BOARD_WAIT)
        except asyncio.TimeoutError:
            return {"available": False, "building": True, "reason": building}
    done = cache.get(ckey)
    return done["data"] if done else {"available": False, "reason": "The board could not be built just now."}


_EW_CACHE: Dict[int, Dict[str, Any]] = {}
EW_TTL = 3600.0


@app.get("/api/earnings-week")
async def earnings_week_calendar(
    offset: int = Query(0, ge=-8, le=8, description="Weeks from this one"),
    quick: bool = Query(False, description="Answer 'building' after a few seconds on a first build instead of waiting"),
) -> Dict[str, Any]:
    """Who reports this week, grouped by day. Needs no ticker loaded.

    Cached for an hour per week. The scan is ~150 provider calls and takes tens of
    seconds cold, which is far too slow for a tab a reader opens casually — and
    earnings dates move on the scale of days, not minutes.
    """
    def build() -> Dict[str, Any]:
        with yf_provider_mod.background():                # the same scan
            out = earnings_week_mod.build(YF_PROVIDER, offset=offset)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    # Served from the last build while a fresh one runs (_served_while_rebuilt).
    # The week a cached answer covers is part of its key, so a Monday never
    # serves last week's list as this week's.
    week = earnings_week_mod.week_bounds(offset)[0].strftime("%Y-%m-%d")
    return await _served_while_rebuilt(
        f"earnings-week-{week}", _EW_CACHE, (offset, week), EW_TTL, build,
        "Gathering report dates for about 150 companies. The first scan takes a minute or two.", quick=quick is True)


@app.get("/api/compare")
async def compare_tickers(
    tickers: str = Query(..., description="Comma-separated, 2 to 4 symbols"),
) -> Dict[str, Any]:
    """Side-by-side comparison across swing, position and long-term horizons."""
    wanted = [t for t in (tickers or "").replace(" ", "").split(",") if t]
    return await _run(_compare_payload, wanted)


def _compare_payload(wanted: List[str]) -> Dict[str, Any]:
    """The comparison itself: the endpoint above and Milo's compare tool read the same one. A symbol that names no
    company is left out by name before anything is fetched for it (Handoff 3)."""
    not_found = [s for s in wanted if symbol_check_mod.check(s, loaded_only=True)["status"] in symbol_check_mod.REFUSED]
    if not_found:
        wanted = [s for s in wanted if s not in not_found]
        if len(wanted) < compare_mod.MIN_TICKERS:
            return {"available": False, "not_found": not_found,
                    "reason": "No company found for {}, so there are fewer than {} to compare.".format(
                        ", ".join("'{}'".format(symbol_check_mod.shown(s)) for s in not_found), compare_mod.MIN_TICKERS)}
    def snapshot(sym: str) -> Dict[str, Any]:
        # The same snapshot the Swing tab uses, minus the option chain: the
        # comparison needs technicals and structure, and pulling four chains
        # would triple the wait for numbers it never reads.
        return _swing_snapshot(sym, None, 1, False, include_earnings=False, include_figures=True)

    def longterm_for(sym: str) -> Dict[str, Any]:
        # analyse_holding(provider, ticker) — and the module is imported as
        # `longterm`, not `longterm_mod`. Both wrong first time, and a bare
        # except would have hidden it as "no long-term data" forever.
        try:
            return {"holding": longterm.analyse_holding(PROVIDER, sym)}
        except Exception as exc:
            logging.getLogger("uvicorn.error").warning(
                "compare: long-term unavailable for %s: %s", sym, exc)
            return {}

    out = compare_mod.build(snapshot, longterm_for, wanted)
    if not_found:
        out["not_found"] = not_found
    # The read across the comparison. The tab's own subtitle said the
    # disagreement between horizons "is the useful part" and then left the
    # reader to find it by eye across twenty-six rows.
    out["take"] = compare_mod.take(out)
    out["generated_at"] = datetime.now(timezone.utc).isoformat()
    return out


@app.get("/api/pe-history/{ticker}")
async def pe_history_panel(ticker: str, years: int = Query(10, ge=2, le=20)) -> Dict[str, Any]:
    """Weekly trailing P/E and quarterly revenue growth, from SEC filings."""
    def build() -> Dict[str, Any]:
        out = pe_history_mod.build(YF_PROVIDER, ticker, years=years)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/valuation-inputs/{ticker}")
async def valuation_inputs(ticker: str) -> Dict[str, Any]:
    """What a reader's valuation scenarios start from: reported figures with
    their sources and dates, and the company's own history. Never a forecast;
    see app/analytics/valuation_inputs.py."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That does not look like a symbol.")

    def build() -> Dict[str, Any]:
        out = valuation_inputs_mod.build(YF_PROVIDER, sym)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/fair-value/{ticker}")
async def fair_value_panel(ticker: str) -> Dict[str, Any]:
    """A fair value range against the name's own multiple, what analysts say,
    and a dividend score. Each block says on its own when it has nothing."""
    return await _run(fair_value_mod.build, YF_PROVIDER, ticker)


@app.get("/api/valuation/{ticker}")
async def valuation_workspace(ticker: str, refresh: bool = False) -> Dict[str, Any]:
    """The fair-value workspace: a sourced, deterministic DCF with scenarios,
    sensitivities, a reverse DCF and the complementary models that fit this
    kind of business. See app/valuation/METHODS.md."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That does not look like a symbol.")
    return await _run(lambda: valuation_service.clean(valuation_service.build(YF_PROVIDER, sym, force=refresh)))


@app.post("/api/valuation/{ticker}/run")
async def valuation_run(ticker: str, payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """The same workspace for the reader's edited assumptions. Stateless: it
    computes and returns, and saves nothing."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That does not look like a symbol.")
    edits = payload if isinstance(payload, dict) else {}
    out = await _run(lambda: valuation_service.clean(valuation_service.build(
        YF_PROVIDER, sym, edits=edits, light=bool(edits.get("light")))))
    if out.get("input_errors"):
        raise HTTPException(status_code=400, detail="; ".join(out["input_errors"]))
    return out


@app.post("/api/valuation/{ticker}/sotp")
async def valuation_sotp(ticker: str, payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Sum of the parts from reported segment operating income, at the
    reader's multiples (or the DCF's implied one until they choose)."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That does not look like a symbol.")
    body = payload if isinstance(payload, dict) else {}
    mults = body.get("multiples") if isinstance(body.get("multiples"), dict) else {}
    clean: Dict[str, float] = {}
    for name, raw in list(mults.items())[:40]:
        if raw in (None, ""):
            continue
        try:
            x = float(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="A segment multiple is not a number.")
        if not (0.0 <= x <= 200.0) or x != x:
            raise HTTPException(status_code=400, detail="Segment multiples must be between 0 and 200.")
        clean[str(name)[:120]] = x
    um = body.get("unallocated_multiple")
    try:
        um = None if um in (None, "") else float(um)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="The unallocated multiple is not a number.")
    if um is not None and not (0.0 <= um <= 200.0):
        raise HTTPException(status_code=400, detail="The unallocated multiple must be between 0 and 200.")
    edits = {k: body.get(k) for k in ("drivers", "wacc", "base", "equity") if isinstance(body.get(k), dict)}
    return await _run(lambda: valuation_service.clean(valuation_service.sotp_model(YF_PROVIDER, sym, clean, um, edits)))


@app.get("/api/valuation/{ticker}/comps")
async def valuation_comps(ticker: str, peers: str = "") -> Dict[str, Any]:
    """Peer multiples and what they imply, market-relative and labelled so."""
    sym = (_setup_symbols(ticker, 1) or [None])[0]
    if not sym:
        raise HTTPException(status_code=400, detail="That does not look like a symbol.")
    chosen = _setup_symbols(peers, valuation_service.MAX_PEERS) if peers else []
    return await _run(lambda: valuation_service.clean(valuation_service.comps(YF_PROVIDER, sym, chosen)))


def _bars_body(sym: str, df, digits: int) -> Dict[str, Any]:
    """A frame of bars as the charts read them: one array per column."""
    since = (getattr(df, "attrs", None) or {}).get("stand_in_since")
    df = df.dropna(subset=["Close"])

    def col(name, places=digits):
        if name not in df:
            return None
        return [None if v != v else round(float(v), places) for v in df[name]]
    out = {
        "available": True,
        "ticker": sym,
        "dates": [str(i.date()) for i in df.index],
        "open": col("Open"), "high": col("High"), "low": col("Low"),
        "close": col("Close"), "volume": col("Volume", 0),
        "bars": int(len(df)),
    }
    if since:
        # the feed did not answer, and these are the bars Optic last read: said, with when (Phase 09, S02)
        out.update(stale=True, stale_since=since, stale_note="The feed did not answer just now; these are the bars Optic last read.")
    return out


@app.get("/api/weekly-bars/{ticker}")
async def weekly_bars(ticker: str,
                      span: str = Query("10y", description="10y, or max for the whole history")
                      ) -> Dict[str, Any]:
    """Ten years of weekly bars for the charts' 1W size.

    `/api/weekly-bars`, not `/api/weekly/{ticker}`: `/api/weekly` is the Weekly
    update panel, and a client function named after it collided with that
    panel's own loadWeekly -- the later declaration silently won.

    The weekly chart was rolled up from the two years of daily bars the ticker
    payload carries: 105 weeks, so a 200-week average -- on the 1D chart as a
    200-day one -- could never draw on 1W, and its key said it needed 200 bars.
    Ten years is about 520 weeks. Labelled by each week's Monday, as the feed
    labels them, which is also what makes a mid-week trade snap to its own week
    rather than the one before.

    `span=max` is every week since the listing, for the All range. See
    daily_bars: All drew the ten years, and called them all.
    """
    sym = ticker.strip().upper()
    period = "max" if span == "max" else "10y"

    def build() -> Dict[str, Any]:
        df = YF_PROVIDER.history(sym, period=period, interval="1wk")
        if df is None or df.empty:
            return {"available": False, "ticker": sym,
                    "reason": "No weekly history for {}.".format(sym)}
        return _bars_body(sym, df, 4)
    return await _run(build)


@app.get("/api/daily-bars/{ticker}")
async def daily_bars(ticker: str) -> Dict[str, Any]:
    """Every daily bar since the listing, for the charts' All range.

    The ticker payload carries two years of daily bars, which is what every
    other range draws, and All drew those two years as well: NVDA's began in
    October 2024, reported as "NVDA did not IPO in 2024, this is not accurate to
    the ALL button". Its own request, made when All is drawn on daily bars,
    because the whole history is thousands of bars (6,966 for NVDA, back to its
    first session in January 1999; 16,296 for IBM, to 1962) and most charts
    never ask for it.

    Split-adjusted, as the feed's history is, so a 1999 NVDA close is four
    cents: prices to six places, as the ticker payload sends them, where four
    would round that close by a tenth of a percent.
    """
    sym = ticker.strip().upper()

    def build() -> Dict[str, Any]:
        df = YF_PROVIDER.history(sym, period="max", interval="1d")
        if df is None or df.empty:
            return {"available": False, "ticker": sym,
                    "reason": "No daily history for {}.".format(sym)}
        out = _bars_body(sym, df, 6)
        # how far back the free feed goes and what it adjusts, said under the chart (round three, app/chart_routes.py)
        listed = (getattr(df, "attrs", None) or {}).get("first_trade_date")
        out["history"] = chart_routes.history_limit(sym, out["dates"], listed=listed)
        return out
    return await _run(build)


@app.get("/api/trendlines/{ticker}")
async def trendlines_panel(ticker: str,
                           period: str = Query("1y"),
                           intraday: str = Query("", description="An /api/intraday range key"),
                           window: str = Query("", description="That size's window"),
                           session: str = Query("", description="That chart's session")) -> Dict[str, Any]:
    """Trend lines fitted to pivots, and whether price has broken one.

    `intraday` fits them to that rung's bars instead of a year of daily ones,
    with times rather than dates, so the chart can anchor each line on the bar
    it was fitted to. Off under a day until now, which left Auto trend lines a
    switch that drew nothing on every size below 1D."""
    sym = ticker.strip().upper()
    spec = intraday_spec(intraday, window, session) if intraday else None
    if intraday and not spec:
        return {"available": False,
                "reason": "Unknown intraday range {!r}.".format(intraday)}
    if not spec and period not in _DAILY_PERIODS:
        return {"available": False, "reason": "Unknown period {!r}.".format(period[:12])}

    def build() -> Dict[str, Any]:
        if spec:
            df = intraday_bars(sym, spec)
        else:
            df = YF_PROVIDER.history(sym, period=period, interval="1d")
        out = trendlines_mod.build(df)
        out["ticker"] = sym
        out["period"] = spec["period"] if spec else period
        if spec:
            out["intraday"] = intraday
            out["dates"] = [i.isoformat() for i in df.index] if df is not None and len(df) else []
        else:
            out["dates"] = ([str(i.date()) for i in df.index]
                            if df is not None and len(df) else [])
        return out
    return await _run(build)


@app.get("/api/take-chart/{ticker}")
async def take_chart_panel(ticker: str, span: str = Query("1y", description="3m, 6m, 1y, 2y or 5y")) -> Dict[str, Any]:
    """The chart inside a Milo take: daily candles over the span, the support and resistance levels and
    the trend lines (app/analytics/take_chart.py). The same function gave Milo the levels it quoted
    (CONTEXT `chart_levels`), so the chart draws what the answer says."""
    sym = ticker.strip().upper()

    def build() -> Dict[str, Any]:
        df = YF_PROVIDER.history(sym, period="5y", interval="1d")
        out = take_chart_mod.build(df, span)
        out["ticker"] = sym
        window = out.pop("_window", None)
        if out.get("available") and window is not None:
            out["chart"] = _bars_body(sym, window, 4)
        return out
    return await _run(build)


@app.get("/api/forex")
async def forex_panel(q: str = Query("", max_length=40)) -> Dict[str, Any]:
    """Currency pairs with their macro driver and what each one reads across to."""
    def build() -> Dict[str, Any]:
        out = forex_mod.build(YF_PROVIDER, q)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/stockmap")
async def stockmap(template: str = Query("sector-month", max_length=40),
                   sector: Optional[str] = Query(None, max_length=8)) -> Dict[str, Any]:
    """A screen laid out as a treemap or a bubble chart.

    `sector` drills into one fund's largest holdings, which is what clicking a
    sector tile asks for. The template is unchanged by the drill, so whatever
    was being measured stays measured one level down.
    """
    def build() -> Dict[str, Any]:
        out = stockmaps_mod.build(YF_PROVIDER, template, sector=sector)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/extras/{ticker}")
async def extras(ticker: str,
                 benchmark: str = Query("SPY", max_length=8)) -> Dict[str, Any]:
    """Dividends, splits, off-exchange short volume and relative performance.

    One endpoint for four small datasets rather than four: they are all
    per-symbol, all cheap, and a client that wants one usually wants the rest.
    """
    sym = ticker.strip().upper()

    def build() -> Dict[str, Any]:
        return {
            "ticker": sym,
            "actions": extras_mod.corporate_actions(YF_PROVIDER, sym),
            "short_volume": extras_mod.short_volume(sym),
            "relative": extras_mod.relative_performance(YF_PROVIDER, sym, benchmark),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    return await _run(build)


@app.get("/api/crypto-sentiment")
async def crypto_sentiment() -> Dict[str, Any]:
    """The crypto fear and greed index — a risk-appetite reading, not a forecast."""
    return await _run(extras_mod.crypto_sentiment)


@app.get("/api/snapshots")
async def list_snapshots() -> Dict[str, Any]:
    """What ledger backups exist. Listing only — no download, because the file
    is the whole record and this endpoint is open like every other read."""
    rows = snapshots.existing()
    return {
        "snapshots": rows,
        "keep": snapshots.KEEP,
        "every_hours": snapshots.EVERY_HOURS,
        "note": "Copies live beside the ledger on the same volume, so they cover "
                "corruption and accidental wipes but not loss of the volume.",
    }


@app.get("/api/alerts")
async def list_alerts(request: Request, limit: int = Query(50, ge=1, le=200),
                      unseen: bool = False) -> Dict[str, Any]:
    """The alert inbox, plus what delivery would still need.

    The delivery detail (which server settings are missing, the last attempt) is the
    owner's to read: it named environment variables to every visitor before
    2026-10-20. Anyone else is told only whether email delivery is on."""
    status = alerts_mod.delivery_status()
    delivery = ({**status, "last_attempt": dict(alerts_mod.LAST_ATTEMPT) or None,
                 "undelivered_recent": alerts_mod.undelivered_recent()}
                if _is_owner(request) else
                {"enabled": bool(status.get("enabled")), "blockers": [],
                 "note": "These alerts are shown in Optic; email delivery is not set up for readers."})
    return {
        "alerts": alerts_mod.recent(limit=limit, unseen_only=unseen),
        # the read flags are the owner's, so the count of unread is too (BUG-072, Phase 10)
        "unseen": alerts_mod.unseen_count() if _is_owner(request) else None,
        "kinds": alerts_mod.KINDS,
        "delivery": delivery,
    }


@app.post("/api/alerts/seen")
async def alerts_seen(request: Request, payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Mark the scan alerts read.

    Open, so nobody is prompted for a token for having looked at the inbox
    (tests/test_write_guard.py). But there is one inbox for the deployment, and
    its read flags are the owner's: a visitor's call, with an empty body,
    marked every alert read for everyone. So only a caller the write guard
    accepts changes them, and anyone else is told nothing was marked."""
    try:
        _write_guard(request)
    except HTTPException:
        return {"marked": 0, "shared": False,
                "detail": "The inbox's read state is the owner's, so nothing was marked."}
    ids = payload.get("ids")
    return {"marked": alerts_mod.mark_seen(ids if isinstance(ids, list) else None), "shared": True}


@app.post("/api/alerts/clear")
async def alerts_clear(request: Request) -> Dict[str, Any]:
    _write_guard(request)
    return {"removed": alerts_mod.clear()}


# Keyed on the status `_write_guard` chose, so the rule stays that function's
# and only the wording is this route's.
_READ_GUARD_COPY = {
    401: "These are other people's problem reports, so reading them needs the "
         "write token. Every research panel stays open to everyone.",
    403: "That request did not look like it came from this page. The write "
         "token in a header works from anywhere; a browser session needs the "
         "page to send its CSRF header.",
    503: "Problem reports are readable by the operator, and this deployment "
         "has no OPTIC_WRITE_TOKEN set to tell who that is. Set one in the "
         "platform's variables. The reports themselves are safe: they are "
         "stored either way.",
}


def _feedback_cors(request: Request) -> Dict[str, str]:
    """CORS headers for /api/feedback, which is posted to from other origins.

    The client sends a problem report to theopticterminal.com from whatever
    build it happens to be served by, so anywhere but production this is a
    cross-origin POST, and the JSON content type makes it a preflighted one.
    No credentials: the report carries no cookie and no session, so there is
    nothing here for a forged request to ride on and nothing to widen by
    allowing it. `feedback_mod.cors_origin` is the allow-list.

    `Vary: Origin` whatever the outcome. The body is identical for every origin
    but this header is not, and a cache that missed that would hand one origin
    a decision that was made about another.
    """
    headers = {"Vary": "Origin"}
    allowed = feedback_mod.cors_origin(request.headers.get("origin") or "")
    if allowed:
        headers["Access-Control-Allow-Origin"] = allowed
    return headers


@app.options("/api/feedback")
async def feedback_preflight(request: Request) -> Response:
    """The preflight the POST below needs. Without it OPTIONS 405s and no
    cross-origin report is ever sent, because the browser never gets as far as
    the POST. An origin outside the allow-list gets the same 204 without an
    allow header, which the browser reads as a refusal."""
    cors = _feedback_cors(request)
    if "Access-Control-Allow-Origin" in cors:
        cors["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        cors["Access-Control-Allow-Headers"] = "Content-Type"
        # A day. The preflight is pure policy and the policy is a constant.
        cors["Access-Control-Max-Age"] = "86400"
    return Response(status_code=204, headers=cors)


@app.post("/api/feedback")
async def submit_feedback(request: Request,
                          payload: Dict[str, Any] = Body(default={})) -> Response:
    """One reader-reported problem.

    No `_write_guard`. That guard protects the terminal's own state, and this
    writes nothing a reader can read back: it appends to a table only the
    operator sees. Requiring the write token would put the report button behind
    a credential and leave it doing nothing for every actual reader, which is
    the failure this endpoint exists to fix.

    Rate limited by address instead, and the send runs off the event loop
    because it opens an SMTP connection.

    Rendered through JSONResponse rather than returned as a dict so the CORS
    headers survive the error paths. An HTTPException is rendered by Starlette's
    own handler, which never sees this route's response object, so a raised 400
    or 429 would reach a cross-origin caller stripped of its allow header. The
    browser would then report an opaque CORS failure and the reader would be
    told the report did not send instead of being told why.
    """
    cors = _feedback_cors(request)
    try:
        # An account first. Asked for as "make sure that when someone wants to
        # report a problem, they need to login with their account", so the
        # operator knows who filed it and can write back. A session cookie
        # rides on this now, so the CSRF pair is checked as on every other
        # signed-in write.
        reporter = auth_deps.current_user(request)
        if not reporter:
            raise HTTPException(
                status_code=401,
                detail="Sign in to report a problem, so we can write back to you.")
        auth_deps.csrf_guard(request)
        auth_ratelimit.guard(request, "feedback", auth_ratelimit.client_ip(request))
        message = payload.get("message")
        if not isinstance(message, str) or not message.strip():
            raise HTTPException(status_code=400, detail="A report needs a message.")

        page = payload.get("page") if isinstance(payload.get("page"), str) else ""
        reply = payload.get("reply_to") if isinstance(payload.get("reply_to"), str) else ""
        # Taken from the request, not from the body: a client-supplied
        # User-Agent is just another string the reporter typed.
        agent = request.headers.get("user-agent") or ""

        out = await _run(feedback_mod.submit, message, page, reply, agent, reporter, deployed_commit())
        auth_ratelimit.record("feedback", auth_ratelimit.client_ip(request))
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code,
                            content={"detail": exc.detail}, headers=cors)
    return JSONResponse(content=out, headers=cors)


@app.get("/api/feedback")
async def read_feedback(request: Request,
                        limit: int = Query(50, ge=1, le=200),
                        resolved: bool = Query(
                            False, description="Include reports already marked resolved"),
                        status: Optional[str] = Query(
                            None, description="open, resolved or all"),
                        ) -> Dict[str, Any]:
    """The reports, for whoever owns the deployment.

    The signed-in owner alone, as on the Accounts page, not `_write_guard`: each report carries its reporter's email,
    and the write token would let anyone holding that one string read every reader's address and words (BUG-030,
    Phase 10). Both report pages already read it with the owner's session and the CSRF header.
    """
    _owner_session_guard(request)
    # Checked after the guard, so a caller who may not read the reports learns
    # nothing from how a bad value is answered.
    if status is not None and status not in feedback_mod.STATUSES:
        raise HTTPException(status_code=400, detail="status is open, resolved or all.")
    return await _run(feedback_mod.log, limit, resolved, status)


# Refusals for the usage ledger, in its own words rather than the reports'.
_USAGE_GUARD_COPY = {
    401: "This is what the model has cost this deployment, so reading it needs "
         "the owner's sign-in or the write token.",
    403: _READ_GUARD_COPY[403],
    503: "Claude usage is readable by the operator, and this deployment has no "
         "OPTIC_WRITE_TOKEN set to tell who that is. Set one in the platform's "
         "variables. The calls are recorded either way.",
}


@app.get("/api/ai/usage")
async def ai_usage(request: Request) -> Dict[str, Any]:
    """What the model has cost this deployment, by feature, for the owner.

    Asked as "what in the terminal is currently using up my $100 worth of
    credits". Every call records the tokens the API reported in
    `app/ai_store.py`; this adds them up at list prices for today, seven days
    and thirty, with the latest calls. The same guard as the reports: it is the
    operator's account, not a reader's business.
    """
    try:
        _write_guard(request)
    except HTTPException as exc:
        raise HTTPException(status_code=exc.status_code,
                            detail=_USAGE_GUARD_COPY.get(exc.status_code, exc.detail))
    return await _run(ai_store.usage)


@app.get("/api/admin/accounts")
async def admin_accounts(request: Request) -> JSONResponse:
    """Everyone who has made an account, for the owner's Accounts page.

    Asked for as "build the accounts page instead for my domain account only to
    view". So the signed-in owner and nobody else: not `_write_guard`, whose
    write token would let anyone holding that string read every reader's email.
    The owner is ADMIN_EMAILS with a verified address (auth/admin.py), and the
    CSRF header is required as on every owner request made with a cookie.
    Nobody else learns anything from the refusal but that the page is not
    theirs."""
    _owner_session_guard(request)
    out = await _run(auth_store.accounts_overview)
    # Never kept by a browser or a proxy: it is a list of people's addresses.
    return JSONResponse(content=out, headers={"Cache-Control": "no-store"})


def _owner_session_guard(request: Request) -> None:
    """The signed-in, verified owner with the CSRF header, and nobody else: the
    owner pages that read about other people (Accounts, Metrics)."""
    refusal = HTTPException(status_code=403, detail="This page is for the owner of this site.")
    if not auth_admin.configured():
        raise refusal
    try:
        user = auth_deps.current_user(request)
    except (sqlite3.Error, OSError):
        raise HTTPException(status_code=503, detail="The accounts database is unavailable.")
    if not user:
        raise HTTPException(status_code=401,
                            detail="Sign in with the owner's account to see this page.")
    if not auth_admin.is_admin(user):
        raise refusal
    auth_deps.csrf_guard(request)


@app.get("/api/admin/symbol-misses")
async def admin_symbol_misses(request: Request) -> JSONResponse:
    """Links to symbols Optic could not show since the server started (Handoff 3), for finding bad links: each
    attempted text with its count, when it was seen and the pages the links were on. The owner only, as Metrics."""
    _owner_session_guard(request)
    return JSONResponse(content=symbol_check_mod.misses(), headers={"Cache-Control": "no-store"})


@app.get("/api/admin/metrics")
async def admin_metrics(request: Request) -> JSONResponse:
    """Sign-ups, active accounts, retention, Milo questions and plans, counted
    from Optic's own tables (app/metrics.py) for the owner's Metrics page. Asked
    for on 2026-10-23 with no third-party analytics. Counts only, no addresses,
    and the same guard as the Accounts page."""
    _owner_session_guard(request)
    out = await _run(metrics_mod.overview)
    return JSONResponse(content=out, headers={"Cache-Control": "no-store"})


@app.get("/api/admin/usage-signals")
async def admin_usage_signals(request: Request) -> JSONResponse:
    """The owner's three signals as raw counts (app/usage.py): stocks opened from Home, questions to Milo,
    visits and returns within a week. The same guard as Metrics; counts only, no ids, no addresses."""
    _owner_session_guard(request)
    out = await _run(usage_mod.signals)
    return JSONResponse(content=out, headers={"Cache-Control": "no-store"})


@app.post("/api/usage")
async def usage_event(request: Request) -> Dict[str, Any]:
    """One of the page's two usage events (app/usage.py): a stock opened from Home, or a visit. Anyone may send
    one, signed in or not, because the signals are about readers who have no account yet. What keeps it honest:
    only the named events, a body of at most 1 KB, a burst limit per reader and one per address (held in memory,
    never stored), the CSRF check when a session cookie rides along, and nothing personal in the row."""
    raw = await request.body()
    if len(raw) > usage_mod.MAX_BODY:
        raise HTTPException(status_code=413, detail="That usage event is too large.")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="That usage event is not JSON.")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="That usage event is not an object.")
    event = body.get("event")
    if event not in usage_mod.CLIENT_EVENTS:
        raise HTTPException(status_code=400, detail="Unknown usage event.")
    auth_deps.csrf_guard(request)
    try:
        user = auth_deps.current_user(request)
    except Exception:                                             # noqa: BLE001 - counted as a visitor
        user = None
    actor = usage_mod.actor_for(user, body.get("visitor") if isinstance(body.get("visitor"), str) else None)
    if actor is None:
        raise HTTPException(status_code=400, detail="A usage event needs a reader.")
    if not usage_mod.ADDRESSES.allow(auth_ratelimit.client_ip(request)) or not usage_mod.ACTORS.allow(actor[1]):
        raise HTTPException(status_code=429, detail="Too many usage events. Slow down.")
    wrote = await _run(usage_mod.record, event, actor, symbol=body.get("symbol"),
                       source_screen=body.get("screen"), level=body.get("level"))
    return {"ok": True, "recorded": bool(wrote)}


# Resolving a report, one or all. The same guard as reading them, because it is
# the same person, and writes as well: the token, or the signed-in owner with
# the CSRF header. An update and never a delete (see feedback.resolve).
@app.post("/api/feedback/resolve-all")
async def resolve_all_feedback(request: Request) -> Dict[str, Any]:
    _write_guard(request)
    return await _run(feedback_mod.resolve_open)


@app.post("/api/feedback/{report_id}/resolve")
async def resolve_feedback(request: Request, report_id: str,
                           payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """`{"resolved": true}` marks it resolved, `false` opens it again."""
    _write_guard(request)
    resolved = payload.get("resolved", True)
    if not isinstance(resolved, bool):
        raise HTTPException(status_code=400, detail="resolved is true or false.")
    out = await _run(feedback_mod.resolve, report_id, resolved)
    if out is None:
        raise HTTPException(status_code=404, detail="There is no report with that id.")
    return out


@app.get("/api/econ")
async def econ_catalogue() -> Dict[str, Any]:
    """The economic series available to plot, grouped. No fetch."""
    return econ_mod.catalogue()


@app.get("/api/econ/{code}")
async def econ_series(code: str, years: int = Query(12, ge=1, le=60)) -> Dict[str, Any]:
    """One FRED series, transformed into the form it is actually read in."""
    return await _run(econ_mod.series, code.strip().upper(), years)


@app.get("/api/relperf/{ticker}")
async def relative_performance(ticker: str,
                               fast: str = Query("1m", max_length=4),
                               slow: str = Query("3m", max_length=4)) -> Dict[str, Any]:
    """Where this symbol's return ranks against its peers, over two windows.

    Distinct from /api/extras' relative performance, which is a ratio line
    against one benchmark. This is a percentile against a peer set: it answers
    "how many of them is it beating" rather than "is it beating SPY".
    """
    return await _run(relperf_mod.analyse, YF_PROVIDER, ticker, fast, slow)


@app.get("/api/relperf-scan/{kind}")
async def relative_performance_scan(kind: str,
                                    limit: int = Query(20, ge=1, le=100)) -> Dict[str, Any]:
    """leaders (rank >= 95), laggards (<= 5), cross_up (through 80),
    cross_down (through 20)."""
    allowed = {"leaders", "laggards", "cross_up", "cross_down"}
    if kind not in allowed:
        raise HTTPException(status_code=400,
                            detail="kind must be one of: " + ", ".join(sorted(allowed)))
    return await _run(relperf_mod.scan, YF_PROVIDER, kind, limit)


@app.get("/api/rotation")
async def rotation_panel(tail: int = Query(8, ge=2, le=20)) -> Dict[str, Any]:
    """Sector relative rotation: strength against momentum, both centred on 100."""
    def build() -> Dict[str, Any]:
        out = rotation_mod.build(YF_PROVIDER, tail=tail)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/backtest/strategies")
async def backtest_strategies() -> Dict[str, Any]:
    """The rule sets the Chart tab's Backtest widget can test, with their
    parameters and defaults (app/analytics/backtest.py)."""
    return {"strategies": backtest_mod.catalogue(), "timeframes": backtest_mod.TIMEFRAMES,
            "cost_bps": backtest_mod.COST_BPS}


@app.get("/api/backtest/{ticker}")
async def backtest(ticker: str, request: Request,
                   strategy: str = Query("macd_turn_below_zero"),
                   timeframe: str = Query("1d"),
                   years: Optional[float] = Query(None, ge=0.25, le=20)) -> Dict[str, Any]:
    """One strategy on one symbol's history, beside buy and hold and random
    entries with the same exposure. Strategy parameters ride as query
    arguments named as in the catalogue (fast=12&max_bars=35...)."""
    sym = ticker.upper().strip()
    if strategy not in backtest_mod.BY_ID:
        raise HTTPException(status_code=422, detail="Unknown strategy.")
    if timeframe not in backtest_mod.TIMEFRAMES:
        raise HTTPException(status_code=422, detail="Unknown timeframe.")
    known = {p["id"] for p in backtest_mod.BY_ID[strategy]["params"]}
    raw = {k: v for k, v in request.query_params.items() if k in known}

    def build() -> Dict[str, Any]:
        if timeframe == "1d":
            frame = YF_PROVIDER.history(sym, period="max", interval="1d")
        elif timeframe == "5m":
            # Sixty sessions is the free feed's limit for five-minute bars.
            bars = YF_PROVIDER.intraday_history(sym, period="60d", interval="5m")
            try:
                splits = YF_PROVIDER.splits(sym)
            except Exception:                                   # noqa: BLE001
                splits = []
            frame = backtest_mod.intraday_frame(bars, splits)
        else:
            bars = YF_PROVIDER.intraday_history(sym, period="730d", interval="60m")
            try:
                splits = YF_PROVIDER.splits(sym)
            except Exception:                                   # noqa: BLE001
                splits = []
            frame = backtest_mod.intraday_frame(bars, splits, four_hour=(timeframe == "4h"))
        out = backtest_mod.run(frame, strategy, raw, years=years, timeframe=timeframe)
        out["ticker"] = sym
        return out

    return await _run(build)


@app.get("/api/stop-check/{ticker}")
async def stop_check(ticker: str,
                     stop: float = Query(..., gt=0),
                     entry: Optional[float] = Query(None, gt=0),
                     buffer: float = Query(stops_mod.DEFAULT_BUFFER_ATR, ge=0, le=2),
                     account: Optional[float] = Query(None, gt=0),
                     risk_pct: float = Query(1.0, gt=0, le=10)) -> Dict[str, Any]:
    """Whether a stop sits at a round number, where a buffered one would go and
    what it costs (app/analytics/stops.py). The entry defaults to the last
    close; ATR is the 14-day average true range of daily bars."""
    sym = ticker.upper().strip()

    def build() -> Dict[str, Any]:
        from .analytics import technicals as tech_mod
        df = YF_PROVIDER.history(sym, period="6mo", interval="1d")
        if df is None or df.empty or len(df) < 20:
            return {"available": False, "reason": "Not enough daily history for an ATR."}
        a = float(tech_mod.atr(df).iloc[-1])
        last = float(df["Close"].iloc[-1])
        out = stops_mod.check(entry or last, stop, a, buffer, account, risk_pct)
        out.update(ticker=sym, last_close=round(last, 4), atr_as_of=str(df.index[-1])[:10])
        return out

    return await _run(build)


@app.get("/api/pairs/{ticker}/peers")
async def pair_peers(ticker: str) -> Dict[str, Any]:
    """Candidates to pair with: names in the same sector fund as this one (or
    the whole 143-name universe if it is in none), ranked by how closely their
    daily returns moved with its over the last year."""
    sym = ticker.upper().strip()

    def build() -> Dict[str, Any]:
        import numpy as np
        import pandas as pd
        from .analytics.stockmaps import SECTOR_HOLDINGS
        names = {h["symbol"]: h.get("name") for rows in SECTOR_HOLDINGS.values() for h in rows}
        funds = [f for f, rows in SECTOR_HOLDINGS.items() if any(h["symbol"] == sym for h in rows)]
        pool = sorted({h["symbol"] for f in funds for h in SECTOR_HOLDINGS[f]} - {sym}) if funds else sorted(set(names) - {sym})
        closes = relperf_mod._peer_closes(YF_PROVIDER)
        mine = YF_PROVIDER.history(sym, period="1y", interval="1d")
        if mine is None or mine.empty or closes is None or closes.empty:
            return {"available": False, "reason": "No price history to compare."}
        s = mine["Close"].astype(float)
        s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
        r = np.log(s).diff()
        cols = [c for c in pool if c in closes.columns]
        other = np.log(closes[cols].copy())
        other.index = pd.to_datetime(other.index).normalize()
        rr = other.diff()
        joined = rr.join(r.rename("__me__"), how="inner").dropna(subset=["__me__"])
        corr = joined.drop(columns="__me__").corrwith(joined["__me__"]).dropna().sort_values(ascending=False)
        return {"available": True, "ticker": sym, "sector_funds": funds,
                "peers": [{"symbol": k, "name": names.get(k), "corr": round(float(v), 2)} for k, v in corr.head(8).items()],
                "method": "Correlation of daily log returns over the last year, against names in the same sector "
                          "fund{}. Correlated returns are where a pair starts, not proof of one: the pair test "
                          "checks whether the spread comes back.".format("" if funds else " (none found; the whole universe)")}

    return await _run(build)


@app.get("/api/pairs/{ticker}")
async def pair_test(ticker: str, request: Request, b: str = Query(..., min_length=1, max_length=12)) -> Dict[str, Any]:
    """Two stocks' spread now, and the pairs rule walked forward out of sample
    (app/analytics/pairs.py). Rule parameters ride as entry_z, exit_z, stop_z."""
    a_sym, b_sym = ticker.upper().strip(), b.upper().strip()
    raw = {k: v for k, v in request.query_params.items() if k in {p["id"] for p in pairs_mod.PARAMS}}

    def build() -> Dict[str, Any]:
        fa = YF_PROVIDER.history(a_sym, period="max", interval="1d")
        fb = YF_PROVIDER.history(b_sym, period="max", interval="1d")
        return pairs_mod.run(a_sym, b_sym, fa, fb, raw)

    return await _run(build)


@app.get("/api/seasonality/{ticker}")
async def seasonality_panel(ticker: str) -> Dict[str, Any]:
    """Calendar effects: month of year, day of week, turn of month.

    Deliberately not part of the swing payload. It reads fifteen years of daily
    bars for the ticker and the benchmark, and the answer changes about as often
    as the calendar does — there is no reason to pay for it on every ticker load.
    """
    def build() -> Dict[str, Any]:
        out = seasonality_mod.build(YF_PROVIDER, ticker.upper().strip())
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


def _num(value: Any) -> Optional[float]:
    """NaN and inf are not JSON. A silent null is better than a 500 on one bar."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if out != out or out in (float("inf"), float("-inf")) else round(out, 6)


@app.get("/api/global")
async def global_panel() -> Dict[str, Any]:
    """The overnight session worldwide, ordered by the clock.

    Cached for the same reason the sector board is: eighteen symbols of six-month
    history is a slow pull, and every one of these markets is shut by the time a US
    reader loads the page, so the numbers do not change intraday.
    """
    def build() -> Dict[str, Any]:
        now = time.time()
        hit = getattr(app.state, "global_cache", None)
        if hit and now - hit["at"] < 900:
            out = dict(hit["data"])
            out["cache_age_seconds"] = int(now - hit["at"])
            return out
        out = global_mod.build(YF_PROVIDER)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        app.state.global_cache = {"at": now, "data": out}
        out["cache_age_seconds"] = 0
        return out
    return await _run(build)


@app.get("/api/stage")
async def stage_reading(
    symbol: str = Query(..., description="Provider symbol, e.g. PLTR or ^GSPC"),
) -> Dict[str, Any]:
    """Weinstein stage for one symbol, from every weekly close since its listing.

    Its own endpoint rather than a field on each chart payload, because the
    stage belongs to the instrument and not to the range on screen: a 3-month
    chart holds about thirteen weeks, far short of a 30-week average, so it
    fetches its own history whatever the chart shows. A query parameter for the
    reason `/api/instrument` gives: `^GSPC` and `ES=F` do not survive a path.

    Always YF_PROVIDER, for the same reason as the instrument chart: it is the
    one feed that carries indices, futures and crypto as well as stocks.
    """
    return await _run(stage_mod.for_symbol, YF_PROVIDER, symbol)


# The instrument page's tiles describe the instrument, not the stretch of it on
# screen, so they come from one year of daily bars whatever range the chart is
# on. They were computed from the chart's own bars: on 1M the snapshot had 22
# and gave up ("insufficient history"), leaving four of the five tiles blank,
# and on 3M "From 52-week high" was measured from the high of three months and
# the 200-day average had nothing to average. A year is what the macro panel
# computes the same figures from, so a tile also agrees with the row clicked to
# reach it.
INSTRUMENT_STATS_PERIOD = "1y"


@app.get("/api/instrument")
async def instrument_chart(
    symbol: str = Query(..., description="Provider symbol, e.g. ^VIX or DX-Y.NYB"),
    range_: str = Query("1y", alias="range"),
    ids: str = Query("", description="Optional indicator ids"),
) -> Dict[str, Any]:
    """Full history for one cross-asset instrument.

    A query parameter rather than a path segment on purpose: these symbols contain
    characters that do not survive a path cleanly — `^VIX`, `DX-Y.NYB`, `USDJPY=X`
    and `HG=F` all break or get mangled by a router that splits on slashes and
    normalises dots.

    Always YF_PROVIDER. The brokerage feed covers tradeable equities and options;
    an index level, a yield proxy and a currency cross are not that, so routing
    this through PROVIDER would return nothing for exactly the rows this serves.
    """
    def build() -> Dict[str, Any]:
        sym = (symbol or "").strip()
        known = {i["symbol"]: i for i in macro_mod.INSTRUMENTS}
        frame = YF_PROVIDER.history(sym, period=range_, interval="1d")
        if frame is None or frame.empty:
            raise HTTPException(status_code=404,
                                detail="No history for '{}'.".format(sym))
        meta = known.get(sym, {})
        # A year of bars for the tiles (INSTRUMENT_STATS_PERIOD), the chart's
        # own when it is on a year, and the chart's own as well if the year
        # cannot be had, which is what the tiles were computed from before.
        stats = frame
        if range_ != INSTRUMENT_STATS_PERIOD:
            year = YF_PROVIDER.history(sym, period=INSTRUMENT_STATS_PERIOD, interval="1d")
            if year is not None and not year.empty:
                stats = year
        # Same quote reconciliation the strip applies, and for the same reason
        # twice over: the figure is wrong on a futures row without it, and a
        # drill-down that recomputed it from the bars would disagree with the
        # row the reader clicked to get here.
        snap = series_stats_mod.apply_quote(
            macro_mod.snapshot(stats, meta.get("label") or sym),
            series_stats_mod.live_quotes(YF_PROVIDER, [sym]).get(sym), frame=stats, symbol=sym)
        close = frame["Close"].astype(float)
        wanted = [i for i in (ids or "").replace(" ", "").split(",") if i]
        extras = {}
        if wanted:
            extras = indicators_mod.compute(frame, wanted)
        return {
            "available": True,
            "symbol": sym,
            "label": meta.get("label") or sym,
            "name": meta.get("name"),
            "note": meta.get("note"),
            "about": meta.get("about"),
            "group": meta.get("group"),
            "range": range_,
            "dates": [str(i.date()) for i in frame.index],
            "open": [_num(v) for v in frame["Open"]] if "Open" in frame else None,
            "high": [_num(v) for v in frame["High"]] if "High" in frame else None,
            "low": [_num(v) for v in frame["Low"]] if "Low" in frame else None,
            "close": [_num(v) for v in close],
            "volume": ([_num(v) for v in frame["Volume"]]
                       if "Volume" in frame and frame["Volume"].notna().any() else None),
            "snapshot": snap,
            "indicators": extras,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    return await _run(build)


@app.get("/api/indicator-registry")
async def indicator_registry_route() -> Dict[str, Any]:
    """What each indicator Milo can explain is (app/indicator_registry.py, Handoff 7): the definitions at each
    knowledge level, the formula, the limits and the definition's source. A fixed text, cached a day."""
    return indicator_registry_mod.public()


@app.get("/api/indicators/{ticker}")
async def indicator_panel(
    ticker: str,
    ids: str = Query("", description="Comma-separated indicator ids"),
    range_: str = Query("2y", alias="range"),
    anchor: str = Query("", description="Anchor date for VWAP, YYYY-MM-DD"),
    intraday: str = Query("", description="An /api/intraday range key, e.g. 5 or 60"),
    window: str = Query("", description="That size's window, as /api/intraday takes it"),
    session: str = Query("", description="That chart's session, as /api/intraday takes it"),
    weekly: bool = Query(False, description="Compute on weekly bars"),
) -> Dict[str, Any]:
    """Optional indicators, computed only for the ids asked for.

    A catalogue endpoint rather than more fields on the ticker payload: nine
    indicators on every request would be work nobody asked for on most page loads,
    and the reader picks these deliberately.

    **`intraday` computes them on the chart's own intraday bars.** Every study
    was switched off under a day, because these were daily bars and the chart
    lines them up with its own bars by counting back from the newest: a daily
    Bollinger band drawn over five-minute candles would put last March on this
    morning. Same frame /api/intraday draws, so the lines are bar for bar with
    the candles. Its own parameter rather than a value of `range`, because
    "1d" and "5d" are both a daily period and an intraday key.

    VWAP is anchored at the first bar of the size's own window there, which is
    where the chart opens, whatever longer history came with it. The one-line
    readings are dropped, as they are written in sessions and a bar is not one.
    """
    def build() -> Dict[str, Any]:
        sym = ticker.upper().strip()
        wanted = [i for i in (ids or "").replace(" ", "").split(",") if i]
        spec = intraday_spec(intraday, window, session) if intraday else None
        if intraday and not spec:
            return {"available": False,
                    "reason": "Unknown intraday range {!r}. Expected one of: {}.".format(
                        intraday, ", ".join(sorted(INTRADAY_SPECS)))}
        if not spec and range_ not in _DAILY_PERIODS:      # a caller's string was a new cache entry (S01)
            return {"available": False, "reason": "Unknown range {!r}.".format(range_[:12])}

        def frame_for(symbol: str):
            if spec:
                return intraday_bars(symbol, spec)
            # `max`, the All range's whole history, from the feed the chart's
            # bars came from (daily_bars, weekly_bars). The brokerage feed is
            # asked for a number of days, and would have read `max` as a year.
            source = PROVIDER if symbol == sym and range_ != "max" else YF_PROVIDER
            # Weekly bars for a weekly chart. Daily studies were drawn over it,
            # lined up from the newest bar, so a 1W chart of two years carried
            # the last five months of a daily Bollinger band stretched across it.
            return source.history(symbol, period=range_,
                                  interval="1wk" if weekly else "1d")

        hist = frame_for(sym)
        if hist is None or hist.empty:
            if spec:
                return {"available": False, "ticker": sym,
                        "reason": "No intraday bars came back for {}.".format(sym)}
            raise HTTPException(status_code=404,
                                detail="No price data found for '{}'.".format(sym))
        bench = None
        if "rs" in wanted:
            frame = frame_for("SPY")
            if frame is not None and not frame.empty:
                bench = frame["Close"].astype(float)
        intraday_anchor = None
        if spec:
            # The first bar of the size's own window, where the chart opens,
            # rather than the start of the longer history behind it.
            start = intraday_view_start(list(hist.index), spec["view"])
            intraday_anchor = hist.index[start].isoformat() if start else None
        out = indicators_mod.compute(hist, wanted, bench=bench,
                                     anchor=intraday_anchor if spec else (anchor or None))
        if spec and out.get("available") is not False:
            # Times, not dates: the chart's x-axis is minutes here.
            out["dates"] = [ts.isoformat() for ts in hist.index]
            for result in (out.get("indicators") or {}).values():
                result.pop("reading", None)
            out["intraday"] = intraday
            out["interval"] = spec["interval"]
        elif weekly:
            out["interval"] = "1wk"
        out["ticker"] = sym
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/indicators/wavetrend/{ticker}")
async def wavetrend_panel(
    ticker: str,
    range_: str = Query("10y", alias="range", description="A daily or weekly period; ten years unless the chart asks"),
    intraday: str = Query("", description="An /api/intraday range key, e.g. 5 or 60"),
    window: str = Query("", description="That size's window, as /api/intraday takes it"),
    session: str = Query("", description="That chart's session, as /api/intraday takes it"),
    weekly: bool = Query(False, description="Compute on weekly bars"),
    channel_len: int = Query(wavetrend_mod.CHANNEL_LEN, ge=2, le=200, description="The EMA of the typical price"),
    avg_len: int = Query(wavetrend_mod.AVG_LEN, ge=2, le=200, description="The EMA that smooths it into WT1"),
    ma_len: int = Query(wavetrend_mod.MA_LEN, ge=1, le=50, description="The simple average of WT1 that is WT2"),
    ob1: float = Query(wavetrend_mod.OVERBOUGHT[0], gt=0, le=300, description="First overbought level"),
    ob2: float = Query(wavetrend_mod.OVERBOUGHT[1], gt=0, le=300, description="Second overbought level"),
    os1: float = Query(wavetrend_mod.OVERSOLD[0], ge=-300, lt=0, description="First oversold level"),
    os2: float = Query(wavetrend_mod.OVERSOLD[1], ge=-300, lt=0, description="Second oversold level"),
    pivot_lookback: int = Query(wavetrend_mod.PIVOT_LOOKBACK, ge=1, le=20,
                                description="Bars either side of a WT2 pivot"),
) -> Dict[str, Any]:
    """WaveTrend on the chart's own bars (app/analytics/wavetrend.py): WT1, WT2 and their difference, the
    crosses, the divergences and what followed them.

    Its own route rather than an id of /api/indicators, whose answers are lines and a reading: this one carries
    signals and a measurement of them. The bar parameters are that route's, read the same way, so the pane is
    bar for bar with the candles. Daily bars default to ten years, the pattern base rates' history, because the
    measurement is only as good as the number of signals in the window; the pane draws the bars in view.
    """
    sym = ticker.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    if ob2 < ob1 or os2 > os1:
        raise HTTPException(status_code=400,
                            detail="The second levels are the outer ones: ob2 at or above ob1, os2 at or below os1.")

    def build() -> Dict[str, Any]:
        spec = intraday_spec(intraday, window, session) if intraday else None
        if intraday and not spec:
            return {"available": False,
                    "reason": "Unknown intraday range {!r}. Expected one of: {}.".format(
                        intraday, ", ".join(sorted(INTRADAY_SPECS)))}
        if not spec and range_ not in wavetrend_mod.PERIODS:
            return {"available": False,
                    "reason": "Unknown range {!r}. Expected one of: {}.".format(
                        range_, ", ".join(sorted(wavetrend_mod.PERIODS)))}
        if spec:
            hist = YF_PROVIDER.intraday_history(sym, period=spec["period"], interval=spec["interval"],
                                                prepost=spec["prepost"])
        else:
            # the feed the chart's bars came from, as /api/indicators chooses it: the brokerage feed would read
            # `max` as a year
            source = PROVIDER if range_ != "max" else YF_PROVIDER
            hist = source.history(sym, period=range_, interval="1wk" if weekly else "1d")
        if hist is None or hist.empty:
            if spec:
                return {"available": False, "ticker": sym,
                        "reason": "No intraday bars came back for {}.".format(sym)}
            raise HTTPException(status_code=404, detail="No price data found for '{}'.".format(sym))
        out = wavetrend_mod.build(hist, channel_len=channel_len, avg_len=avg_len, ma_len=ma_len,
                                  overbought=(ob1, ob2), oversold=(os1, os2), lookback=pivot_lookback,
                                  intraday=bool(spec))
        out["ticker"] = sym
        out["interval"] = spec["interval"] if spec else ("1wk" if weekly else "1d")
        if spec:
            out["intraday"] = intraday
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/patterns/base-rates")
async def pattern_base_rates(force: bool = Query(False)) -> Dict[str, Any]:
    """Measured base rates for each pattern.

    Cached on disk for a month. The full build walks 43 names over ten years of
    daily bars detecting candles bar by bar, which takes about ninety seconds.
    Far too slow to sit in a page load, and the numbers move so slowly that a
    stale month is not a meaningful staleness.
    """
    def build() -> Dict[str, Any]:
        return pattern_stats_mod.load(YF_PROVIDER, force=force)
    return await _run(build)


@app.get("/api/patterns/{ticker}")
async def pattern_read(ticker: str) -> Dict[str, Any]:
    """Chart patterns, candles and supply/demand zones for one name."""
    def build() -> Dict[str, Any]:
        sym = ticker.upper().strip()
        hist = PROVIDER.history(sym, period="2y", interval="1d")
        if hist is None or hist.empty:
            raise HTTPException(status_code=404,
                                detail="No price data found for '{}'.".format(sym))
        quote = PROVIDER.quote(sym)
        spot = quote.get("price") or float(hist["Close"].iloc[-1])
        out = patterns_mod.analyse(hist, spot=spot)
        out["ticker"] = sym
        # Base rates ride along so the panel can show the measured outcome next
        # to each label without a second request. Never computed on this path —
        # if the cache is cold the panel says so rather than blocking the page.
        out["base_rates"] = pattern_stats_mod.load(provider=None)
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/scanners/groups")
async def scanner_groups() -> Dict[str, Any]:
    """The scan groups, so the tab can present a menu rather than a flat list."""
    def build() -> Dict[str, Any]:
        return {"groups": scanners_mod.groups() + [dict(
        relperf_mod.SCAN_GROUP,
        count=len(relperf_mod.SCAN_DEFS),
        scans=[{"id": d["id"], "name": d["name"], "looks_for": d["looks_for"]}
               for d in relperf_mod.SCAN_DEFS],
    )],
                # "700-name scale" sat beside a Scan page counting 2,983 symbols (Phase 12 editorial pass)
                "note": ("Grouped by the question each scan asks. Premarket movers, "
                         "short-squeeze watch and quality screens are not offered: "
                         "Optic has no premarket quotes, short interest or fundamentals "
                         "for every name it screens.")}
    return await _run(build)


@app.get("/api/scanners")
async def scanner_catalogue() -> Dict[str, Any]:
    """The scans on offer, and whether there is a ranking to run them over."""
    def build() -> Dict[str, Any]:
        ranking = _cached_ranking()
        job = _ensure_ranking(ranking)
        rows = (ranking or {}).get("ranked") or []
        return {
            "scans": scanners_mod.catalogue(),
            "ready": bool(rows),
            "considered": len(rows),
            "universe_size": (ranking or {}).get("universe_size"),
            "building": job,
        }
    return await _run(build)


@app.get("/api/figures/registry")
async def figures_registry(response: Response) -> Dict[str, Any]:
    """What each financial figure is: definitions at every knowledge level, formulas, periods, bases.

    Served as data so the Dossier, Compare and Milo's sources read one copy (owner's Handoff 1); the page asks
    once per session. An hour of browser cache: the entries change only with a deploy, which bumps `version`."""
    response.headers["Cache-Control"] = "public, max-age=3600"
    return figures_mod.public()


@app.get("/api/figures/{ticker}")
async def figures_for(ticker: str) -> Dict[str, Any]:
    """One company's registered figures, each with its value, period, inputs and source. The same values
    /api/ticker carries under `figures`, for a page that does not load the whole snapshot."""
    sym = ticker.upper().strip()
    try:
        return await _run(figures_mod.for_ticker, PROVIDER, sym, YF_PROVIDER)
    except Exception as exc:                                        # noqa: BLE001 - said figure by figure
        return figures_mod.unavailable(sym, "The figures could not be worked out just now ({}).".format(
            public_errors.public(exc)))


@app.get("/api/segments/{ticker}")
async def segments_panel(ticker: str,
                         force: bool = Query(False)) -> Dict[str, Any]:
    """Revenue and operating income by segment, product and geography.

    Read from each filing's XBRL instance document, because SEC's companyfacts
    API is consolidated only and carries no dimensions at all. Parsing is capped
    per call and cached per accession, so a cold panel reports what it has not
    read rather than holding the page. See app/analytics/segments.py.
    """
    sym = (ticker or "").upper().strip()
    # the company facts name each period and reconcile each table (Handoff 2); loaded only once the symbol has filings
    return await _run(segments_mod.build, sym, force, sec=lambda: figures_mod.load_via(YF_PROVIDER, sym))


@app.get("/api/insiders/{ticker}/history")
async def insider_history(ticker: str, years: int = Query(5, description="2, 5 or 10")) -> Dict[str, Any]:
    """One company's open-market insider purchases and sales over 2, 5 or 10 years: Yahoo's latest rows and, before
    them, the SEC's own Form 4 filings (Pass 2). Makes no SEC request on the reader's time: what is not yet read is
    read in the background, and `coverage` says how much is still to come."""
    from . import insider_fill
    sym = ticker.upper().strip()
    if not re.fullmatch(r"[A-Z0-9.\-]{1,10}", sym):
        raise HTTPException(status_code=400, detail="Not a ticker symbol.")
    if years not in insider_fill.HISTORY_YEARS:
        raise HTTPException(status_code=422, detail="years must be 2, 5 or 10.")

    def build() -> Dict[str, Any]:
        failed = False
        try:
            raw = YF_PROVIDER.insiders(sym)
        except Exception:                                    # noqa: BLE001 - the feed down; the SEC may still answer
            raw, failed = {}, True
        out = insider_fill.history(sym, raw or {}, years, yahoo_failed=failed)
        out["yahoo_answered"] = bool((raw or {}).get("transactions"))
        return out
    return await _run(build)


@app.get("/api/insiders/latest")
async def insiders_latest(limit: int = Query(40, ge=1, le=200),
                          purchases: bool = Query(True),
                          show: str = Query("", description="trades, buys or all"),
                          ticker: str = Query("", max_length=10),
                          force: bool = Query(False)) -> Dict[str, Any]:
    """Form 4 transactions across the market, newest filing first.

    Enrichment is capped per call and cached per accession, so a cold cache
    returns what it managed and reports how many filings it has not read yet
    rather than holding the page for half a minute. See app/insiders.py.
    `show` overrides `purchases`, which is kept for a page that still sends it.
    """
    return await _run(insiders_mod.latest, limit, purchases, force,
                      insiders_mod.ENRICH_BUDGET, ticker, show or None)


@app.get("/api/analysts/latest")
async def analysts_latest(days: int = Query(7, ge=1, le=45),
                          show: str = Query("", description="upgrades, downgrades, initiated, "
                                                            "raised or lowered"),
                          rating: str = Query("", description="buy, hold or sell"),
                          limit: int = Query(200, ge=1, le=500)) -> Dict[str, Any]:
    """Analysts' rating and price-target actions across the covered names,
    newest first. Read from the feed the server keeps (see app/analysts.py);
    a request downloads nothing."""
    return await _run(analysts_mod.feed, days, show or None, rating or None, limit)


@app.get("/api/analysts/{ticker}")
async def analysts_for(ticker: str, limit: int = Query(20, ge=1, le=200),
                       days: Optional[int] = Query(None, ge=1, le=3650),
                       show: str = Query("", description="as /api/analysts/latest"),
                       rating: str = Query("", description="buy, hold or sell")
                       ) -> Dict[str, Any]:
    """One name's analyst actions, read directly, whatever the name: the
    Analysts page's search, and the widget beside a chart."""
    return await _run(analysts_mod.for_symbol, YF_PROVIDER, ticker, limit, days,
                      show or None, rating or None)


# A request in words, read as the screener's filters (app/analytics/scan_request.py).
SCAN_REQUEST_MAX = 300


async def _read_request(request: Request, text: str) -> Tuple[Dict[str, Any], str, List[str], List[str], Optional[str]]:
    """A request in words read as the screener's filters: by the fixed rules, which cost nothing, and only for words
    they leave over by Milo, behind its allowance, once (the reading is kept). (reading, read_by, unread words,
    unsupported phrases, a note.)"""
    reading = await _run(scan_request_mod.read, text)
    read_by, unread, unsupported, note = "terminal", list(reading["leftover"]), [], None
    if unread:
        key = scan_request_mod.cache_key(text)
        stored = await _run(ai_store.kept, "scan", key)
        if stored:
            reading, read_by, unread = stored[0], "pulse", []
            unsupported = list(reading.get("unsupported") or [])
        elif ai.available().get("enabled") is not True:
            note = "Milo is not configured here, so only this screen's own reading was used."
        else:
            try:
                _spend_guard(request)
                _count_question(request, "scan")
            except HTTPException as exc:
                note = str(exc.detail)
            else:
                got = await _run(ai.read_scan_request, text, screener_mod.describe())
                if got and got.get("available"):
                    reading = {
                        "filters": screener_mod.parse_filters(got.get("filters")),
                        "states": screener_mod.parse_states(got.get("states")),
                        "sort": got.get("sort") if got.get("sort") in screener_mod.FIELD_BY_ID
                        else "score",
                        "direction": got.get("direction") or "desc",
                        "unsupported": got.get("unsupported") or [],
                    }
                    read_by, unread = "pulse", []
                    unsupported = list(reading["unsupported"])
                    await _run(ai_store.keep, "scan", key, reading)
                else:
                    note = (got or {}).get("reason") or "Milo could not read it this time."

    return reading, read_by, unread, unsupported, note


@app.post("/api/screener/read")
async def screener_read(request: Request, payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """A request in words, read as filters the reader reviews before anything runs (Handoff 8, the Describe-It
    screener). Each filter comes in plain English with its period; each phrase nothing can screen for is named
    ("strong moat"), never replaced by another filter. Runs nothing: the reader edits, then presses Run."""
    text = re.sub(r"\s+", " ", str(payload.get("text") or "")).strip()[:SCAN_REQUEST_MAX]
    if not text:
        raise HTTPException(status_code=400, detail="Describe what you are looking for.")
    reading, read_by, unread, unsupported, note = await _read_request(request, text)
    filters = screener_mod.parse_filters(reading.get("filters") or [])
    states = screener_mod.parse_states(reading.get("states") or [])
    sort = reading.get("sort") if reading.get("sort") in screener_mod.FIELD_BY_ID else "score"
    # what could not be read, as phrases: the rules' own, or the phrases Milo said nothing can screen for
    unmapped = list(unsupported) if read_by == "pulse" else list(reading.get("unmapped") or [])
    fund = screener_mod.needs_fundamentals(filters, sort)
    if fund:
        await _run(sec_frames_mod.ensure)          # warm, so the run does not wait (a background read, free)
    return {
        "text": text, "read_by": read_by, "note": note, "unmapped": unmapped,
        "filters": [dict(f, said=screener_mod.plain(f), label=screener_mod.FIELD_BY_ID[f["field"]]["label"],
                         family=screener_mod.FIELD_BY_ID[f["field"]].get("family", "price")) for f in filters],
        "states": [{"id": k, "label": screener_mod.STATE_BY_ID[k]["label"]} for k in states],
        "sort": sort, "direction": reading.get("direction") or "desc", "needs_fundamentals": fund,
    }


@app.post("/api/screener/ask")
async def screener_ask(request: Request,
                       payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Find the symbols a request in words describes.

    Asked for as a box on the Scan tab: "add this in the discover -> scan tab
    for users to look for stocks based on their requests". The screener does the
    finding over the ranking the named scans share; this reads the request into
    its filters and says what it read and what it could not.

    Read here first, which costs nothing. Words left over go to Pulse, behind
    the allowance Pulse's chat has, and what it reads is kept, so a request is
    paid for once. Without the assistant (a guest, or none configured) the
    reading is what could be read here, and the words it could not are named.
    """
    text = re.sub(r"\s+", " ", str(payload.get("text") or "")).strip()[:SCAN_REQUEST_MAX]
    if not text:
        raise HTTPException(status_code=400, detail="Describe what you are looking for.")
    reading, read_by, unread, unsupported, note = await _read_request(request, text)

    filters, states = reading.get("filters") or [], reading.get("states") or []
    spec = {"filters": filters, "states": states, "sort": reading.get("sort") or "score",
            "direction": reading.get("direction") or "desc"}
    out: Dict[str, Any] = {
        "text": text, "read_by": read_by, "spec": spec,
        "understood": (reading.get("understood") if read_by == "terminal"
                       else scan_request_mod.labels(filters, states)) or [],
        "unread": unread, "unsupported": unsupported, "note": note,
    }
    if not filters and not states:
        # Run with nothing set, the screen would answer with every ranked name,
        # which is not what was asked for.
        out["result"] = None
        return out

    def build() -> Dict[str, Any]:
        ranking = _cached_ranking()
        job = _ensure_ranking(ranking)
        res = screener_mod.run(ranking, filters=filters, states=states,
                               sort=spec["sort"], direction=spec["direction"])
        if job is not None:
            res["building"] = job
            if not res.get("available"):
                res["reason"] = _building_reason(job)
        elif not res.get("available") and _unbuilt_reason():
            res["reason"] = _unbuilt_reason()
        return res

    out["result"] = await _run(build)
    return out


@app.get("/api/screener/fields")
async def screener_fields() -> Dict[str, Any]:
    """The filter vocabulary, so the builder is generated rather than duplicated.

    Same reason /api/watches/catalogue exists: three watch conditions once
    compared a stored parameter against a vocabulary spelled somewhere else, and
    all three stored fine, evaluated fine and never fired.
    """
    return screener_mod.describe()


@app.post("/api/screener")
async def screener_run(payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Free-form screening over the cached ranking.

    POST rather than GET because the body is a list of bounds, and encoding that
    into a query string would be a second format to parse. It reads no state and
    writes none: this is a filter over rows already on disk, so it is deliberately
    outside _write_guard.
    """
    # A limit that is not a whole number is the caller's mistake, answered as
    # one: int("abc") inside the build was a 500.
    try:
        limit = int(payload.get("limit") or screener_mod.DEFAULT_LIMIT)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="The limit is a whole number of rows.")

    def build() -> Dict[str, Any]:
        ranking = _cached_ranking()
        job = _ensure_ranking(ranking)
        fundamentals = None
        if screener_mod.needs_fundamentals(payload.get("filters"), str(payload.get("sort") or "")):
            # Handoff 8: revenue growth and the debt ratio come from SEC's filings, read for the whole universe in the
            # background the first time a day; until then the screen says so rather than running without them
            fundamentals = sec_frames_mod.ensure()
            if fundamentals is None:
                st = sec_frames_mod.status()
                if st.get("error") and not st.get("running"):
                    return {"available": False, "retry": True,
                            "reason": "SEC's filings could not be read just now, so a screen on revenue growth or the "
                                      "debt ratio cannot run. Nothing was screened; try again in a few minutes."}
                return {"available": False, "building": {"what": "sec", "started": st.get("started")},
                        "reason": "Reading revenue and balance sheets from SEC's filings for the whole universe. The "
                                  "first screen of the day that asks for them takes about a minute; this checks "
                                  "again every 5 seconds, and nothing partial is shown meanwhile."}
        out = screener_mod.run(
            ranking,
            filters=payload.get("filters"),
            states=payload.get("states"),
            sort=str(payload.get("sort") or "score"),
            direction=str(payload.get("direction") or "desc"),
            limit=limit,
            fundamentals=fundamentals,
        )
        screen_log_mod.record(out, str(payload.get("text") or "")[:SCAN_REQUEST_MAX] or None)
        if job is not None:
            out["building"] = job
            if not out.get("available"):
                out["reason"] = _building_reason(job)
        elif not out.get("available") and _unbuilt_reason():
            out["reason"] = _unbuilt_reason()
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


@app.get("/api/scanners/{scan_id}")
async def scanner_run(scan_id: str, limit: int = Query(scanners_mod.DEFAULT_LIMIT,
                                                       ge=1, le=100)) -> Dict[str, Any]:
    """Run one named scan over the cached ranking.

    Cheap by construction: the expensive part — downloading and scoring roughly
    three thousand symbols — already happened in the background, so this is a
    filter and a sort over rows that exist. That is the whole reason the scans
    are defined against the ranking's metrics rather than against anything
    needing a fresh per-symbol fetch.
    """
    def build() -> Dict[str, Any]:
        # Relative-performance scans rank a 143-name peer set, not the screener's
        # cached ranking, so they cannot be expressed as a filter over it. They
        # are shaped identically on the way out, which is what lets the Scan tab
        # render both without knowing the difference.
        if relperf_mod.scan_by_id(scan_id):
            out = relperf_mod.run_scan(YF_PROVIDER, scan_id, limit=limit)
        else:
            ranking = _cached_ranking()
            job = _ensure_ranking(ranking)
            out = scanners_mod.run(ranking, scan_id, limit=limit)
            if job is not None:
                out["building"] = job
                if not out.get("available"):
                    out["reason"] = _building_reason(job)
            elif not out.get("available") and _unbuilt_reason():
                out["reason"] = _unbuilt_reason()
        out["generated_at"] = datetime.now(timezone.utc).isoformat()
        return out
    return await _run(build)


def _screen_candidates(limit: int = 8) -> Optional[Dict[str, Any]]:
    """The screener's current ranking, for questions that name no ticker.

    "Recommend me some swings" has nothing to work from: no symbol in the question
    and, on the home tab, nothing in the browser either. The terminal already
    knows the answer — the screener ranks the NASDAQ every scan and the result is
    cached on disk — so it is handed over rather than the reader being told to go
    look somewhere else.

    What travels is deliberately partial: price and the trend metrics the screen
    itself computed. There is no option chain, no gamma and no flow here, because
    those cost a full per-symbol fetch. The note says so, because the alternative
    is a model filling the gap with plausible invented flow.
    """
    import json as _json                       # local: main.py has no json import

    try:
        # screen.CACHE_PATH is the single definition of where this lives; building
        # the path again here would drift the moment TRACKER_DATA_DIR changes.
        with open(screen_mod.CACHE_PATH) as fh:
            blob = _json.load(fh)
    except (OSError, ValueError):
        return None
    rows = ((blob or {}).get("ranking") or {}).get("ranked") or []
    if not rows:
        return None

    keep = ("symbol", "price", "score", "sma20", "sma50", "sma200", "roc20", "roc60",
            "range_position", "volume_expansion", "atr_pct")
    out = []
    for row in rows[:limit]:
        item = {k: row.get(k) for k in keep if row.get(k) is not None}
        item["factors"] = [f.get("label") for f in (row.get("factors") or [])[:5]]
        out.append(item)

    # Enrich with the things a criteria question actually filters on.
    #
    # "Small tech company with a decent valuation reporting soon" cannot be
    # answered from a momentum ranking: the screen knows price and trend and
    # nothing about sector, size, multiple or earnings date. Without these the
    # model either ignores the criteria or invents the missing fields.
    #
    # Each source is separately cached — profile for a day, earnings for an hour —
    # so this is free on a warm cache and slow exactly once per symbol per day.
    # Failures are per-field and silent: a name missing a P/E should still appear
    # with its sector rather than vanish from the list.
    for item in out:
        symbol = item.get("symbol")
        if not symbol:
            continue
        try:
            prof = YF_PROVIDER.profile(symbol) or {}
            item["sector"] = prof.get("sector")
            item["industry"] = prof.get("industry")
        except Exception:
            pass
        try:
            q = YF_PROVIDER.quote(symbol) or {}
            cap = q.get("market_cap")
            if cap:
                item["market_cap"] = cap
                # Bucket it, because "small company" is the phrasing people use
                # and a raw number invites the model to invent its own cutoffs.
                billions = float(cap) / 1e9
                item["size"] = ("mega" if billions >= 200 else "large" if billions >= 10
                                else "mid" if billions >= 2 else "small")
            for field in ("forward_pe", "trailing_pe", "price_to_book"):
                if q.get(field) is not None:
                    item[field] = q.get(field)
        except Exception:
            pass
        try:
            # earnings_date(), not earnings() — the latter does not exist, and the
            # bare except below would have hidden the AttributeError forever while
            # next_earnings silently stayed absent on every name.
            nxt = YF_PROVIDER.earnings_date(symbol)
            if nxt:
                item["next_earnings"] = str(nxt)
        except Exception:
            pass
    return {
        "ranked": out,
        "universe": (blob or {}).get("key"),
        "note": (
            "The terminal's own screen, ranked by trend and momentum score, enriched "
            "with sector, market-cap bucket, valuation multiples and the next earnings "
            "date so criteria like \"small tech company reporting soon\" can actually be "
            "filtered rather than guessed. Any of those fields may be absent for a "
            "given name; absent means unknown, not zero. These are "
            "the technical metrics the screen computed. Price versus its 20/50/200-day "
            "averages, rate of change, where price sits in its range, volume expansion "
            "and ATR. There is NO option chain, gamma, flow or news here: those need a "
            "per-symbol fetch. Do not state contract prices, greeks, IV, gamma levels or "
            "flow figures for these names. Say the name needs loading for that."
        ),
    }

# Questions about the tape as a whole rather than about one name.
_MARKET_HINTS = (
    "market condition", "the market", "market today", "conditions today", "the tape",
    "why is there", "why so much", "chop", "choppy", "risk on", "risk off",
    "broad market", "indices", "index", "spy", "macro", "cpi", "inflation",
    "fed ", "fomc", "rates", "vix", "volatility today", "breadth", "rotation",
    "what happened today", "how is the market", "market summary",
)


def _wants_market(text: str) -> bool:
    low = (text or "").lower()
    return any(h in low for h in _MARKET_HINTS)


async def _market_context() -> Optional[Dict[str, Any]]:
    """Index levels, breadth, the regime score and today's macro calendar.

    A question like "why is there so much chop today" needs the tape, not a
    ticker — and there was no path to it: no symbol in the question meant no
    auto-load, so CONTEXT stayed at {"active_view": "home"} and the answer became
    a list of things to go and open.

    Served from the daily brief, which is already built and cached, so this costs
    nothing beyond a dict lookup on the common path.
    """
    try:
        brief = await _run(brief_mod.state, YF_PROVIDER, None, False)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("market context failed: %s", exc)
        return None
    return _market_block(brief)


def _market_block(brief: Any) -> Optional[Dict[str, Any]]:
    """The market block from a built daily brief (Milo's context step and its get_market tool)."""
    if not isinstance(brief, dict):
        return None

    overview = brief.get("overview") or {}
    out: Dict[str, Any] = {
        "as_of": brief.get("day"),
        "indices": (overview.get("groups") or {}).get("indices"),
        "sectors": (overview.get("groups") or {}).get("sectors"),
        "mag7": (overview.get("groups") or {}).get("mag7"),
        "sector_breadth_pct": overview.get("sector_breadth_pct"),
        "sectors_above_200d_pct": overview.get("sectors_above_200d_pct"),
        "leaders": overview.get("leaders"),
        "laggards": overview.get("laggards"),
        "written_summary": brief.get("summary"),
        "macro_releases": (brief.get("macro") or {}).get("entries"),
        "calendar": (brief.get("calendar") or {}).get("events"),
    }
    # The index regime score, so a market question gets the same composite the
    # Read tab is built around rather than the model eyeballing percentages.
    try:
        out["index_regime"] = regime_mod.score(overview)
    except Exception:
        pass
    # When it was built, and whether it is an older copy served while a newer one is built: dropped until post-demo
    # Phase 08 (tool audit), so yesterday's brief could reach Milo as if it were today's
    out["built_at"] = brief.get("built_at")
    if brief.get("stale"):
        out["stale"] = True
        out["stale_note"] = ("Yesterday's brief, served while today's is built: its levels, moves and summary are "
                             "yesterday's." if brief.get("previous_day") else
                             "An older copy of today's brief, served while a newer one is built: it may be behind the tape.")
    out["note"] = (
        "Index and sector levels, breadth, the index regime score and the macro "
        "calendar, from the terminal's daily brief. sector_breadth_pct is the share "
        "of sector ETFs up today; sectors_above_200d_pct the share above their own "
        "200-day average. This is the whole-market view; "
        "there is no single-name option chain, gamma or flow here unless a ticker "
        "block also appears in CONTEXT."
    )
    return out

_AUTO_LOADED_CHARS = 22_000
_PORTFOLIO_WORDS = re.compile(
    r"\b(portfolio|positions?|holdings?|exposure|concentrat\w*|diversif\w*|my (?:book|trades|paper)|"
    r"paper trades?|allocation|sector mix|what do i (?:own|hold))\b", re.I)
PORTFOLIO_MAX_PROFILES = 15


def _portfolio_summary(positions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Sector exposure and concentration of the reader's paper trades.

    Weights are notional at entry (price x quantity, x100 for an option), said
    so in the note: current prices are not part of this, and the sector comes
    from each symbol's cached profile. Paper trades only (2026-10-12,
    portfolio-aware research); a linked brokerage reaches Milo separately, as
    `brokerage_portfolio` (_with_linked_portfolio)."""
    rows = []
    for p in positions[:40]:
        if not isinstance(p, dict):
            continue
        sym = str(p.get("ticker") or "").upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", sym):
            continue
        try:
            qty = float(p.get("qty") or 0)
            price = float(p.get("entry_price") or 0)
        except (TypeError, ValueError):
            continue
        mult = 100.0 if str(p.get("instrument") or "").lower() == "option" else 1.0
        rows.append({"ticker": sym, "notional": abs(qty * price * mult)})
    total = sum(r["notional"] for r in rows) or 0.0
    sectors: Dict[str, float] = {}
    profiles: Dict[str, Optional[str]] = {}
    for sym in list(dict.fromkeys(r["ticker"] for r in rows))[:PORTFOLIO_MAX_PROFILES]:
        try:
            profiles[sym] = (YF_PROVIDER.profile(sym) or {}).get("sector")
        except Exception:                                         # noqa: BLE001
            profiles[sym] = None
    for r in rows:
        sec = profiles.get(r["ticker"]) or "Unknown"
        sectors[sec] = sectors.get(sec, 0.0) + r["notional"]
    by_name: Dict[str, float] = {}
    for r in rows:
        by_name[r["ticker"]] = by_name.get(r["ticker"], 0.0) + r["notional"]
    share = (lambda v: round(100.0 * v / total, 1) if total else None)
    return {
        "source": "paper trades the reader entered in Optic; not a brokerage account",
        "positions": len(rows),
        "by_sector": sorted(({"sector": k, "share_pct": share(v)} for k, v in sectors.items()),
                            key=lambda x: -(x["share_pct"] or 0)),
        "largest": sorted(({"ticker": k, "share_pct": share(v)} for k, v in by_name.items()),
                          key=lambda x: -(x["share_pct"] or 0))[:5],
        "note": "Shares are of notional at entry (price x quantity, x100 for options), not of "
                "current value. Sectors from each symbol's profile; Unknown where none was found.",
    }


def _research_deps() -> "desk_research_mod.Deps":
    from .analytics import business as business_mod
    return desk_research_mod.Deps(
        provider=YF_PROVIDER,
        filings=filings_mod.recent,
        business=lambda t: business_mod.latest(t),
        news=lambda t: news_mod.analyse(YF_PROVIDER, t),
        fred_series=lambda code: econ_mod.series(code, years=2),
        events=lambda: events_mod.upcoming(earlier_today=True),
        rate_path=_rate_path_for,
        desk_load=desk_edition_mod.load,
        ex_dividend=_ex_dividend,
        session_state=lambda: session_mod.state(),
        # the figure registry's values, which the pack carries in place of its own copies (Handoff 1)
        figures=lambda t: figures_mod.for_ticker(PROVIDER, t, YF_PROVIDER))


def _research_ticker(context: Optional[Dict[str, Any]]) -> Optional[str]:
    """The company the question is about: the one symbol the question names when it is not the page's, else
    the focus, else the one the server auto-loaded, else the open ticker.

    The question used to lose to the page: "Is NVDA cheap?" asked on AMD's page got AMD's research pack,
    framework and chart levels, while the prompt told Milo a named symbol wins (post-demo Phase 08, from the
    milo-upgrade branch's 5244ea2, audit R1 of 2026-10-25)."""
    ctx = context or {}
    focus = ctx.get("focus") if isinstance(ctx.get("focus"), dict) else {}
    named = ((ctx.get("question_named") or {}).get("symbols") or []) if isinstance(ctx.get("question_named"), dict) else []
    page = str(focus.get("ticker") or "").upper()
    if len(named) == 1 and str(named[0]).upper() != page:
        return str(named[0]).upper()
    if page:
        return page
    auto = ctx.get("auto_loaded")
    if isinstance(auto, dict) and auto:
        return str(next(iter(auto))).upper()
    t = ctx.get("ticker")
    return str(t).upper() if isinstance(t, str) and t else None


async def _with_research(history: List[Dict[str, Any]], context: Optional[Dict[str, Any]],
                         horizon: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Milo's research pack (app/desk/research.py): the underlying sources the
    question turns on, retrieved by the server and bounded in time."""
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    if not last:
        return context
    ctx = dict(context or {})
    sec = ctx.get("desk_section") if isinstance(ctx.get("desk_section"), dict) else None
    try:
        hz_id = horizon_mod.resolve(horizon, last.get("content") or "")[0]
    except Exception:                                           # noqa: BLE001
        hz_id = horizon
    try:
        pack = await _run(desk_research_mod.build, last.get("content") or "", _research_ticker(ctx),
                          _research_deps(), horizon=hz_id, desk_section=sec)
    except Exception as exc:                                    # noqa: BLE001
        logging.getLogger("uvicorn.error").warning("milo research pack skipped: %s", exc)
        return context
    if pack.get("items") or pack.get("not_available"):
        ctx["research"] = pack
    return ctx


# Quarterly cash flow in CONTEXT (audit 2026-11-27, F04 follow-up). On the live evaluation copy the real model made no
# get_cash_flow call for "What were AAPL's Q4 operating cash flow, capex and free cash flow?" on Financials: it
# answered in one round from the context, where the page's statements held the quarterly lines only as raw arrays,
# with capital expenditure negative and no capital spending figure, so 12 statements were removed. The server now
# attaches the same block the tool returns whenever the reader is on Financials or the question is about cash flow.
CASH_FLOW_WORDS = re.compile(r"\b(cash\s*flows?|capex|capital\s+(?:expenditures?|spending)|free\s+cash|fcf|"
                             r"operating\s+cash)\b", re.I)
CASH_FLOW_SECONDS = 8.0


async def _with_cash_flow(history: List[Dict[str, Any]], context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    ctx = context or {}
    focus = ctx.get("focus") if isinstance(ctx.get("focus"), dict) else {}
    view = focus.get("view") or ctx.get("view") or ctx.get("active_view")
    asked = bool(CASH_FLOW_WORDS.search(str((last or {}).get("content") or "")))
    ticker = _research_ticker(ctx)
    if not ticker or not (asked or view == "financials"):
        return context
    try:
        block = await asyncio.wait_for(
            _run(lambda: milo_data.cash_flow(YF_PROVIDER.financials, PROVIDER.quote, ticker,
                                             calendar=milo_data.calendar_via(YF_PROVIDER))),
            timeout=CASH_FLOW_SECONDS)
    except Exception as exc:                                    # noqa: BLE001 - the answer goes out without it
        logging.getLogger("uvicorn.error").warning("milo cash flow block skipped: %s", exc)
        return context
    if block.get("status") != "ok":
        return context
    return dict(ctx, cash_flow=dict(block, note="Loaded by the server for this question from the company's cash flow "
                                                 "statements; the same block get_cash_flow returns."))


# The research framework (app/research/): the assessment for the question's
# mode, computed server-side like the research pack. Bounded: a slow build is
# skipped and the answer goes out without it rather than waiting.
FRAMEWORK_CHAT_SECONDS = 14.0


def _framework_timing(ctx: Dict[str, Any], ticker: str) -> Tuple[Optional[str], Optional[str]]:
    """(next report, last report) from what the page already sent, so routing
    an earnings question costs no extra fetch."""
    nxt = ctx.get("next_earnings_date") if isinstance(ctx.get("next_earnings_date"), str) else None
    last = None
    earn = ctx.get("earnings") if isinstance(ctx.get("earnings"), dict) else {}
    if str(earn.get("ticker") or "").upper() == ticker:
        nxt = nxt or ((earn.get("next_report") or {}).get("date"))
        last = (earn.get("latest_result") or {}).get("date")
    return nxt, last


async def _with_framework(history: List[Dict[str, Any]], context: Optional[Dict[str, Any]],
                          horizon: Optional[str] = None, attachments: Any = None) -> Optional[Dict[str, Any]]:
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    if not last:
        return context
    ctx = dict(context or {})
    ticker = _research_ticker(ctx)
    question = last.get("content") if isinstance(last.get("content"), str) else ""
    nxt, prev = _framework_timing(ctx, ticker or "")
    routing = research_modes.resolve(question, ticker, next_report=nxt, last_report=prev,
                                     saved_horizon=horizon)
    mode = routing.get("mode")
    if mode is None:
        return context
    if mode == "unclear":
        ctx["framework"] = {"routing": routing}
        return ctx
    svc_mode = mode
    if mode in ("pre_earnings", "post_earnings") and routing.get("source") == "timing" and not (nxt or prev):
        svc_mode = "earnings"        # the service reads the calendar itself
    # No `vol_event` from the page (Phase 12 red team, MRT-01): the browser's `vol_surface.event` went into the read
    # that is cached for every reader for ten minutes and into the forecast record that is never edited, so one
    # reader's forged "priced move" became Optic's figure for everyone and decided how that forecast was scored. The
    # read is built as `/api/framework/{t}` builds it; the page's own vol surface still reaches Milo in CONTEXT, as
    # the page's figure.
    try:
        out = await asyncio.wait_for(
            _run(research_service.build, PROVIDER, YF_PROVIDER, ticker, svc_mode, rate=_rate(),
                 budget=FRAMEWORK_CHAT_SECONDS - 2.0),
            timeout=FRAMEWORK_CHAT_SECONDS)
    except Exception as exc:                                    # noqa: BLE001 - includes the timeout
        logging.getLogger("uvicorn.error").warning("milo framework skipped: %s", exc)
        ctx["framework"] = {"routing": routing, "available": False,
                            "reason": "The framework's assessment did not finish in time; answer from the rest."}
        return ctx
    ctx["framework"] = research_milo.compact(out, routing)
    return ctx


async def _with_take_levels(history: List[Dict[str, Any]], context: Optional[Dict[str, Any]],
                            horizon: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The levels and trend lines for the question's timeframe (app/analytics/take_chart.py), so the
    levels Milo quotes are the ones its inline chart draws. One company in scope, or nothing added."""
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    ticker = _research_ticker(dict(context or {}))
    if not last or not ticker:
        return context
    question = last.get("content") if isinstance(last.get("content"), str) else ""
    try:
        hz = horizon_mod.resolve(horizon, question)[0]
    except Exception:                                           # noqa: BLE001
        hz = horizon
    span = take_chart_mod.span_for(hz, question)

    def build() -> Dict[str, Any]:
        df = YF_PROVIDER.history(ticker, period="5y", interval="1d")
        return take_chart_mod.for_context(take_chart_mod.build(df, span), ticker)
    try:
        block = await asyncio.wait_for(_run(build), timeout=6.0)
    except Exception as exc:                                    # noqa: BLE001 - includes the timeout
        logging.getLogger("uvicorn.error").warning("milo take levels skipped: %s", exc)
        return context
    return dict(context or {}, chart_levels=block)


async def _augment_chat_context(history: List[Dict[str, Any]],
                                context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The reader's scope first, then what the question is about.

    "No context" means the question alone: nothing is added. A portfolio
    question with paper trades in the context gets their summary."""
    focus = (context or {}).get("focus") if isinstance((context or {}).get("focus"), dict) else {}
    if focus.get("scope") == "none":
        return context
    out = await _augment_chat_context_lookups(history, context)
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    held = ((out or {}).get("reader_holdings") or {}).get("positions")
    if last and isinstance(held, list) and held and _PORTFOLIO_WORDS.search(last.get("content") or ""):
        out = dict(out or {})
        try:
            out["portfolio_summary"] = await _run(_portfolio_summary, held)
        except Exception as exc:                                  # noqa: BLE001
            logging.getLogger("uvicorn.error").warning("portfolio summary skipped: %s", exc)
    return out


async def _augment_chat_context_lookups(history: List[Dict[str, Any]],
                                        context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Load a ticker the reader named but had not opened.

    Pulse only ever saw whatever the browser happened to have on screen, so asking
    "what is NVDA's gamma saying" from the home tab shipped `{"active_view":
    "home"}` and the honest answer was "I cannot see that". Correct, and useless.
    The terminal *can* compute it, nobody had pressed the button.

    So the server now fetches it. The reader asks about a ticker, the analysis is
    built server-side and handed to the model as context. Note this deliberately
    does not switch the reader's view: they asked a question, not to navigate.
    """
    if not history:
        return context
    last = next((t for t in reversed(history) if t.get("role") != "assistant"), None)
    if not last:
        return context

    already = {(context or {}).get("ticker", "") or ""}
    for key in ("swing", "earnings", "long"):
        block = (context or {}).get(key)
        if isinstance(block, dict):
            already.add((block.get("ticker") or "").upper())
    # Every name on a Compare page arrives with its figures (compare.js, miloCompare). Looking one of them up
    # again made the context lopsided: one name with its whole snapshot, the other with nothing but a rank,
    # and an answer that said it lacked MSFT's figures while the table showed them (audit 2026-10-26).
    cmp = (context or {}).get("compare")
    if isinstance(cmp, dict) and isinstance(cmp.get("rows"), list):
        already.update(str((r or {}).get("ticker") or "").upper() for r in cmp["rows"] if isinstance(r, dict))

    text = last.get("content") or ""
    # Off the event loop: each capitalised word is a directory search, and run here they held every other request
    # (BUG-113, Phase 10)
    named, unknown = await _run(_named_and_unknown, text)
    wanted = [s for s in named if s not in already]
    # What the question is about, for the line under the answer: every symbol it named, the page's own included,
    # and ticker-like tokens no directory knows. Without it the label followed whatever Milo looked up: a BRK-A
    # question read "About SPY", and ZZZZQX asked from Home read "About MSFT" (audit 2026-10-22).
    asked = {"symbols": named, "unknown": unknown}
    if unknown:
        asked["note"] = ("The question names {}, which Optic's symbol directory does not have. Say that no data "
                         "is available for it; do not supply figures for it.".format(", ".join(unknown)))

    if not wanted:
        # No symbol named. Give the question whatever it is actually about.
        out = dict(context or {})
        added = False
        if _wants_candidates(text):
            candidates = await _run(_screen_candidates)
            if candidates:
                out["screen_candidates"] = candidates
                added = True
        if _wants_market(text) and not out.get("macro") and not out.get("read"):
            market = await _market_context()
            if market:
                out["market"] = market
                added = True
        return dict(out if added else (context or {}), question_named=asked)

    out = dict(context or {})
    fetched: Dict[str, Any] = {}
    slow: List[str] = []
    picked = wanted[:_CHAT_MAX_LOOKUPS]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _CHAT_AUTOLOAD_BUDGET
    for symbol in picked:
        try:
            snap = await asyncio.wait_for(_run(_swing_snapshot, symbol, None, 4, True),   # the Options tab's four expiries
                                          timeout=max(0.05, deadline - loop.time()))
        except asyncio.TimeoutError:
            slow.append(symbol)
            continue
        except Exception as exc:                       # a bad symbol must not 500 the chat
            logging.getLogger("uvicorn.error").warning(
                "chat auto-load failed for %s: %s", symbol, exc)
            continue
        # Summarised, not whole. The whole snapshot is about 260,000 characters, which the
        # context budget's 14,000-character section cap dropped entirely: the reader asked
        # for AMD's flow, walls and gamma from Home and Milo was sent only this note saying
        # the data had been fetched (2026-10-15). Each symbol now gets its share of the room.
        fetched[symbol] = milo_tools.compact_snapshot(snap, text, limit=_AUTO_LOADED_CHARS // len(picked))
    if slow:
        out["auto_load_skipped"] = {
            "symbols": slow,
            "note": "Not fetched in time ({:.0f} s): the data sources were slow. Use the tools for these "
                    "symbols, and say plainly if they cannot be retrieved.".format(_CHAT_AUTOLOAD_BUDGET)}
    if fetched:
        out["auto_loaded"] = fetched
        out["auto_loaded_note"] = (
            "Fetched by the server because the question named these symbols and they "
            "were not open in the reader's browser: the same data the tabs show, summarised. "
            "Milo's tools can fetch more."
        )
    out["question_named"] = asked
    return out


@app.get("/api/personas")
async def personas() -> Dict[str, Any]:
    """The response lenses Pulse can adopt.

    Served rather than hardcoded in the client so the two cannot drift — a
    persona the UI offers but the server does not know would silently fall back
    to neutral and look like the setting had no effect.
    """
    return {
        "default": ai.DEFAULT_PERSONA,
        "personas": [
            {"id": key, "glyph": val.get("glyph", ""),
             "label": val["label"], "blurb": val["blurb"]}
            for key, val in ai.PERSONAS.items()
        ],
        # What the choice does and the one thing it cannot, so the menu's
        # promise and the behaviour have one source. Same shape as the
        # knowledge catalogue's, because the menu is now the same menu.
        "changes": ai.PERSONA_CHANGES,
        "never_changes": ai.PERSONA_NEVER_CHANGES,
        # The horizon menu rides here rather than on an endpoint of its own:
        # it renders in the same header, beside the same two controls.
        "horizons": horizon_mod.catalogue(),
    }


# ----------------------------------------------------------------- write guard
#
# The app has no sign-in and that is deliberate: every research endpoint should
# answer anybody who finds the URL. But "anyone may read this" and "anyone may
# rewrite my track record" are separable claims, and they were bundled.
#
# Three endpoints change state — a manual scan opens paper positions, a re-mark
# moves their marks, and clearing the alert inbox deletes rows. On a public URL
# that made the ledger a shared scratchpad: a stranger appending junk trades is
# indistinguishable from the owner doing it, which quietly destroys the one
# thing the record is for.
#
# So: reads stay open to everyone, writes want a token.
#
# Fail-closed in production, open locally. If the token is unset the guard has
# to decide what unset means, and both answers are wrong somewhere — refusing
# breaks a local checkout that never had a token, allowing leaves a forgotten
# deployment wide open. Deciding by whether a hosting platform is present gets
# both right without anyone configuring anything: Railway, Render and Fly all
# announce themselves in the environment, and a laptop does not.
WRITE_TOKEN = os.environ.get("OPTIC_WRITE_TOKEN", "").strip()

# `is_hosted` moved to app/runtime.py: the auth layer needs the same answer for
# the Secure cookie flag and the OAuth redirect URI, and it cannot import this
# module because this module imports its router. Re-exported above, so
# `main.is_hosted()` still resolves.


# Wrong write tokens, per address, for an hour (BUG-030, Phase 10): a guess had no cost. In memory, as the burst caps.
TOKEN_MISSES_PER_HOUR = 20
_token_misses: Dict[str, List[float]] = {}
_token_misses_lock = threading.Lock()


def _token_misses_left(who: str) -> int:
    now = time.time()
    with _token_misses_lock:
        recent = [t for t in _token_misses.get(who, []) if now - t < 3600]
        _token_misses[who] = recent
        if not recent:
            _token_misses.pop(who, None)
        return TOKEN_MISSES_PER_HOUR - len(recent)


def _token_missed(who: str) -> None:
    with _token_misses_lock:
        _token_misses.setdefault(who, []).append(time.time())
        if len(_token_misses) > 4096:
            now = time.time()
            for addr in [a for a, hits in _token_misses.items() if not any(now - t < 3600 for t in hits)]:
                _token_misses.pop(addr, None)


def _is_operator(request: Request) -> bool:
    """Whether this caller is the owner or holds the write token: _write_guard
    answered as a yes or no instead of a refusal."""
    try:
        _write_guard(request)
        return True
    except HTTPException:
        return False


def _signed_in_or_operator(request: Request) -> bool:
    """The sign-in guard of the four addresses that start work (a scan, a price refresh, the catalyst scan, the
    weekly update's plain write), added 2026-12-02 at the owner's request after the audit of 2026-11-27.

    A signed-out visitor is refused with 401 and the same sentence as every other signed-in address
    (`require_user`). Who passes: a signed-in account (a reader, under the cooldowns below), the owner's session,
    or the write token in `X-Optic-Token` (the operator's machine caller, with no session). The answer is whether
    the caller is the operator, so the caller can lift its cooldown for them as it did before.

    A reader's session authorises a state change here, so it is paired with `csrf_guard` as the owner's is in
    `_write_guard`. The token branch needs no second lock: a header another site cannot send is its own proof."""
    if WRITE_TOKEN:
        operator = _is_operator(request)
    else:
        # `_write_guard` ends a local copy with no token in "the historical behaviour": it lets everyone through.
        # That is right for a laptop's ledger and wrong here, where the question is who is signed in, so with no
        # token only the owner's own session is the operator (the same session test the guard makes first).
        operator = False
        if auth_admin.configured():
            try:
                operator = bool(auth_deps.is_admin(request))
                if operator:
                    auth_deps.csrf_guard(request)
            except (sqlite3.Error, OSError):
                operator = False
    if operator:
        return True
    auth_deps.require_user(request)
    auth_deps.csrf_guard(request)
    return False


# The scans a reader can start, and how far apart.
#
# They needed the write token, so on the live site every "Run a scan now",
# "Refresh marks" and "Scan for new catalysts" press by anyone but the owner
# met a prompt for a key they do not have. Asked for as "go through all
# scanning related buttons and make sure they work without the need of an API
# key". They are open now, one at a time and at most this often for anyone but
# the owner, who is never kept waiting:
#
#  * The portfolio scan screens three thousand symbols and analyses a
#    shortlist, and trades the shared record. Half an hour since the last scan
#    of any kind keeps it from being run on a loop, and from earning the feed's
#    rate limit for everyone else on the site.
#  * Marks re-price the open positions, which is a quote each. Two minutes.
#  * The catalyst scan reads the wires by the published rules, which costs a
#    read of feeds cached for fifteen minutes, so a scan sooner than that reads
#    the same stories. Fifteen minutes since the library was last scanned, by
#    anyone or by the schedule. An hour under CATALYST_READER=model, where each
#    scan is a paid call.
PUBLIC_TRACKER_SCAN_EVERY_S = 30 * 60.0
PUBLIC_MARK_EVERY_S = 2 * 60.0
PUBLIC_CATALYST_SCAN_EVERY_S = 15 * 60.0
PUBLIC_MODEL_CATALYST_SCAN_EVERY_S = 60 * 60.0
_PUBLIC_LAST: Dict[str, float] = {}


def public_catalyst_every_s() -> float:
    """How far apart a reader's catalyst scans are, for the reader in use."""
    if catalysts_mod.READER == "model":
        return PUBLIC_MODEL_CATALYST_SCAN_EVERY_S
    return PUBLIC_CATALYST_SCAN_EVERY_S


def _wait_left(since_s: Optional[float], every_s: float) -> float:
    """Seconds until a public run is allowed again, 0 when it is."""
    if since_s is None:
        return 0.0
    return max(0.0, every_s - since_s)


def _cooldown_refusal(what: str, since_s: float, wait_s: float) -> HTTPException:
    """The refusal, in minutes: how long ago rounded down and how long to wait
    rounded up, so the two never add up to more than the wait itself."""
    ago_min = int(since_s // 60)
    left = max(1, int(math.ceil(wait_s / 60.0)))
    ago = ("less than a minute ago" if ago_min < 1 else
           "{} minute{} ago".format(ago_min, "" if ago_min == 1 else "s"))
    return HTTPException(
        status_code=429,
        detail="{} ran {}. The next one can start in {} minute{}.".format(
            what, ago, left, "" if left == 1 else "s"))


def _write_guard(request: Request) -> None:
    """Allow a state-changing request, or explain what it needs.

    The owner comes first, so a signed-in admin is never asked for the token.
    That is the point of the admin flag rather than a convenience: the token is
    a shared secret that has to be pasted into a browser prompt and then lives
    in localStorage, and the person it exists to authenticate already has a
    session that proves who they are much better than a copied string does.

    Paired with `csrf_guard` because in that branch a *cookie* authorises a
    state change, which the token branch never did. SameSite=Lax already
    refuses to send the session cookie on a cross-site POST; this is the second
    lock, and without it another origin could aim the owner's own browser at
    /api/tracker/mark. The token branch does not need it — a header an attacker
    cannot read is itself the proof."""
    # `configured()` first, so an unset ADMIN_EMAILS costs no database read at
    # all. The branch then catches the same two exception families the allowance
    # guard does: resolving a session touches the accounts database, and these
    # four endpoints ran on a token alone long before that database existed. An
    # unmounted volume must not turn a correctly-authenticated write into a 500,
    # so a failure here falls through to the token instead of propagating.
    # OSError as well as sqlite3.Error for the reason given in ai_allowance:
    # opening the database creates its directory first, and os.makedirs on a
    # volume that failed to mount does not raise from sqlite.
    if auth_admin.configured():
        try:
            if auth_deps.is_admin(request):
                auth_deps.csrf_guard(request)
                return
        except (sqlite3.Error, OSError) as exc:
            # Not _allowance_unavailable(): that one says the assistant's daily
            # cap is not being enforced, which is a different fact and would
            # send whoever reads the log looking in the wrong place.
            logging.getLogger("optic").error(
                "could not tell whether this caller is an admin: the accounts "
                "database is unavailable (%s). Falling back to the write token.",
                exc)
    if WRITE_TOKEN:
        supplied = request.headers.get("x-optic-token", "")
        # Constant-time: a plain == leaks the shared prefix through timing, and
        # this token is the only thing standing in front of the ledger.
        who = auth_ratelimit.client_ip(request)
        if supplied and _token_misses_left(who) <= 0:
            raise HTTPException(status_code=429, detail="Too many wrong write tokens from this connection in an "
                                                        "hour. Reading every panel stays open to everyone.")
        if secrets.compare_digest(supplied.encode("utf-8"), WRITE_TOKEN.encode("utf-8")):   # bytes: a non-ASCII str raised (SEC-11)
            return
        if supplied:
            _token_missed(who)
        raise HTTPException(
            status_code=401,
            detail="This action changes the record, so it needs the write token. "
                   "Reading every panel stays open to everyone.",
        )
    if is_hosted():
        raise HTTPException(
            status_code=503,
            detail="Writes are disabled: this deployment has no OPTIC_WRITE_TOKEN "
                   "set, so it refuses to let anonymous callers change the ledger. "
                   "Scheduled scans still run.",
        )
    # Local, no token configured: the historical behaviour.


# ----------------------------------------------------------------- spend guard
#
# /api/chat and /api/research are the only endpoints that cost money, and the
# app is deliberately open — no accounts, no sign-in. Those two facts together
# mean an unmetered spend endpoint on a public URL: one script in a loop could
# drain the Anthropic balance, and the first sign of it would be the bill.
#
# A per-IP token bucket keeps the door open to every real visitor while capping
# what any single caller can spend. It is not security — an attacker with many
# addresses gets many buckets — but it turns "drain the account in a minute"
# into "drain it slowly enough to notice", which is the actual exposure here.
#
# Two limits, doing two different jobs.
#
# The hourly one is a *burst* cap, per address, and it is unchanged: it stops a
# script in a loop, and it applies to guests and account holders alike. It stays
# in memory because losing it on restart costs at most one hour of one caller's
# burst, and a counter is not worth a database round trip.
#
# The daily one is an *allowance*, and it is the reason accounts exist here at
# all. A guest gets a few messages a day so the product can be tried; signing in
# raises it to whatever the account's plan allows. That one is in SQLite, because
# an allowance an attacker can reset by waiting for the next OOM restart (see
# DEPLOY.md) is not an allowance.
#
# **Why signing in raises it rather than verification.** With no SMTP configured
# nobody can verify an address at all, so gating the useful allowance on a click
# in an inbox would leave every account holder on the guest tier and look like a
# bug. The account itself is the friction: it costs an address per allowance, and
# the hourly burst cap still sits over the top.
AI_CALLS_PER_HOUR = int(os.environ.get("AI_CALLS_PER_HOUR", "30"))
# 0 means "an account is required", and that is the default.
#
# Pulse is the one surface in the terminal that spends the operator's money per
# use, and it was the one thing a visitor could spend without leaving a trace
# to meter. Metered by address it was also the easiest thing in the app to get
# more of: a new address is a new allowance.
#
# Everything else stays open to guests. `tests/test_auth_authorization.py`
# holds that line and is the test that catches somebody wrapping the wrong
# router in a login check.
#
# Still an environment variable rather than a literal, so an operator running
# their own copy can re-open it -- set it above zero and the per-address
# metering below works exactly as it did.
GUEST_AI_CALLS_PER_DAY = int(os.environ.get("GUEST_AI_CALLS_PER_DAY", "0"))
# A ceiling over everyone's questions together, the owner's aside (SEC-01, Phase 10 security review). The allowances
# above are per account and per address, accounts are free and unverified (no mail relay, see above), so a script
# registering addresses got a fresh allowance each time with nothing over them all. Counted from milo_questions, so a
# restart does not reset it. At about $0.11 a message (auth/store.py) the default bounds the open spend near $33 a
# day; 0 switches it off. The owner's number to set (D-076); an Anthropic console spend limit still sits outside.
MILO_QUESTIONS_PER_DAY = int(os.environ.get("MILO_QUESTIONS_PER_DAY", "300"))

_ai_calls: Dict[str, List[float]] = {}

_DAY = 86400


# The daily allowance lives in the accounts database, and the assistant must not
# depend on that database being reachable. If it is missing or unmigrated, the
# daily half degrades and the hourly cap carries the load on its own; Pulse keeps
# answering. Failing closed here would mean one broken table takes out the
# feature people came for.
#
# Deliberately not silent: logged once per process, because "the allowance
# stopped being enforced" is exactly the kind of thing that should not be
# discovered on an invoice.
_allowance_warned = False


def _allowance_unavailable(exc: Exception) -> None:
    global _allowance_warned
    if not _allowance_warned:
        _allowance_warned = True
        logging.getLogger("optic").error(
            "assistant daily allowance is not being enforced: the accounts "
            "database is unavailable (%s). The hourly per-address cap still "
            "applies.", exc)


def ai_allowance(request: Request) -> Dict[str, Any]:
    """What this caller may spend today, and how much is left.

    Read by /api/ai-allowance so the assistant panel can say "2 of 5 left, sign
    in for 25" before someone types, rather than after."""
    try:
        user = auth_deps.current_user(request)
        if user and auth_admin.is_admin(user):
            # Reported, not just skipped in the guard. The panel renders this
            # number before anyone types, and showing "3 of 25 left" while
            # nothing is enforcing 25 is the panel lying about the product.
            return {"scope": "admin", "used": 0, "allowed": 0, "left": 0,
                    "enforced": False, "plan": "admin"}
        if user:
            plan = auth_store.subscription(user["id"])
            allowed = int(plan["limits"].get("ai_calls_per_day") or 0)
            bucket = auth_ratelimit.key_bucket(user["id"])
            state = auth_ratelimit.allowance("ai_day", bucket, allowed, _DAY)
            monthly = int(plan["limits"].get("ai_calls_per_month") or 0)
            if monthly:
                month = auth_ratelimit.allowance("ai_month", bucket, monthly, 30 * _DAY)
                state["month"] = month
                # The panel shows one "left" number; it is whichever runs out first.
                state["left"] = min(state["left"], month["left"])
            state["scope"] = "account"
            state["plan"] = plan["plan"]
            state["plan_label"] = plan["label"]
            return state
        state = auth_ratelimit.allowance("ai_day", auth_ratelimit.client_ip(request),
                                         GUEST_AI_CALLS_PER_DAY, _DAY)
        state["scope"] = "guest"
        state["signed_in_allowance"] = auth_store.PLANS["free"]["ai_calls_per_day"]
        # So the panel can say "sign in" before the click rather than showing a
        # composer that answers a 401. Reported as its own fact rather than
        # inferred from `allowed == 0`, which is also what an exhausted
        # allowance looks like and means something different.
        state["requires_account"] = GUEST_AI_CALLS_PER_DAY <= 0
        return state
    except (sqlite3.Error, OSError) as exc:
        # OSError as well as sqlite3.Error: opening the database creates its
        # directory first, and a volume that failed to mount raises from
        # os.makedirs rather than from sqlite. Catching only the sqlite family
        # left the realistic failure — no disk — as a 500 on /api/chat.
        _allowance_unavailable(exc)
        # No `requires_account` here, and that is the point: with the database
        # gone nobody can be identified, the daily cap is not being enforced at
        # all, and telling the panel to demand a sign-in would lock out the
        # account holders it cannot currently see.
        return {"scope": "guest", "used": 0, "allowed": 0, "left": 0,
                "enforced": False,
                "signed_in_allowance": auth_store.PLANS["free"]["ai_calls_per_day"]}


def _count_question(request: Request, kind: str, payload: Optional[Dict[str, Any]] = None) -> None:
    """A question passed `_spend_guard`: the one place it is counted. Writes the `milo_questions` row the owner's
    Metrics table reads and the `milo_question` usage event the three signals' reader count reads, together
    (`kind`: chat, research, earnings_brief, scan, investigation, portfolio). `payload` is what the request sent, for
    the screen, the symbol in focus and the level the event carries; never the question's text. The owner's own are
    recorded and left out there. Never raises."""
    try:
        user = auth_deps.current_user(request)
    except Exception:                                             # noqa: BLE001
        user = None
    metrics_mod.note_question((user or {}).get("id"), kind)
    try:
        given = isinstance(payload, dict)
        payload = payload if given else {}
        ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
        focus = ctx.get("focus") if isinstance(ctx.get("focus"), dict) else {}
        actor = usage_mod.actor_for(user, request.headers.get("x-optic-visitor") or None)
        if actor is None:
            return
        level = knowledge_mod.three(payload.get("mode")) if given else None
        usage_mod.record("milo_question", actor,
                         symbol=focus.get("ticker") if isinstance(focus.get("ticker"), str) else None,
                         source_screen=focus.get("view") if isinstance(focus.get("view"), str) else None, level=level)
    except Exception:                                             # noqa: BLE001
        pass


def _spend_guard(request: Request) -> None:
    try:
        user = auth_deps.current_user(request)
        if user and auth_admin.is_admin(user):
            # Unlimited: both caps, not only the daily one. The operator asked
            # for it, and it is their key.
            #
            # This skipped the daily cap alone for a while, keeping the hourly
            # one as a runaway-loop guard on the grounds that a loop does not
            # care whose key it is spending. That reasoning is still true; what
            # changed is where the guard belongs. A per-address cap inside the
            # app protects nothing once the operator is the one being capped,
            # and it cannot see spend from anywhere else on the same key. A
            # spend limit set in the Anthropic console can, and it caps the
            # balance whatever the app does -- a loop, a bug, or a leaked key.
            #
            # Only a *verified* owner reaches here. `is_admin` requires the
            # address to be confirmed as well as listed, so registering under
            # the owner's address does not buy anyone unlimited use.
            return
        # Before either allowance is charged, so a refusal here costs the reader nothing (SEC-01). Not over a paying
        # reader, whose plan has its own monthly cap: a free spike must not refuse the people paying (cost audit).
        paying = bool(user) and auth_store.subscription(user["id"])["plan"] != "free"
        if MILO_QUESTIONS_PER_DAY > 0 and not paying:
            used = metrics_mod.questions_since(
                (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            if used is not None and used >= MILO_QUESTIONS_PER_DAY:
                logging.getLogger("optic").warning("Milo's server-wide ceiling reached: %d questions in 24 hours", used)
                raise HTTPException(
                    status_code=429,
                    detail="Milo has answered as many questions in the last 24 hours as this server allows, "
                           "so new ones wait until earlier ones pass a day old. Everything else in the "
                           "terminal works as usual.")
        if user:
            limits = auth_store.subscription(user["id"])["limits"]
            # The monthly cap (paid plans only) is checked before the daily
            # spend and recorded after it, so a refusal on either side never
            # uses up the other.
            monthly = int(limits.get("ai_calls_per_month") or 0)
            if monthly and auth_ratelimit.allowance(
                    "ai_month", auth_ratelimit.key_bucket(user["id"]), monthly, 30 * _DAY)["left"] <= 0:
                raise HTTPException(
                    status_code=429,
                    detail="That is {} assistant messages in the last 30 days, which is what this "
                           "plan includes. Each one frees up 30 days after it was sent.".format(monthly))
            auth_ratelimit.spend(
                "ai_day", auth_ratelimit.key_bucket(user["id"]),
                int(limits.get("ai_calls_per_day") or 0), _DAY,
                "That is {} assistant messages today, which is what this plan "
                "includes. The allowance resets 24 hours after each message.".format(
                    limits.get("ai_calls_per_day")))
            if monthly:
                auth_ratelimit.record("ai_month", auth_ratelimit.key_bucket(user["id"]))
        elif GUEST_AI_CALLS_PER_DAY <= 0:
            # Raised inside the try on purpose. If `current_user` threw
            # instead, we are in the except below and cannot tell a guest from
            # an account holder -- and CLAUDE.md is explicit that the assistant
            # survives the accounts database being gone. A 401 there would
            # turn a disk problem into "Pulse is closed to everyone".
            raise HTTPException(
                status_code=401,
                detail="Milo needs a free account. {} messages a day once "
                       "you are in, and everything else in the terminal stays "
                       "open either way.".format(
                           auth_store.PLANS["free"]["ai_calls_per_day"]))
        else:
            auth_ratelimit.spend(
                "ai_day", auth_ratelimit.client_ip(request),
                GUEST_AI_CALLS_PER_DAY, _DAY,
                "Guests get {} assistant messages a day. Create a free account "
                "for {} a day. Everything else in the terminal stays open "
                "either way.".format(
                    GUEST_AI_CALLS_PER_DAY,
                    auth_store.PLANS["free"]["ai_calls_per_day"]))
    except (sqlite3.Error, OSError) as exc:
        _allowance_unavailable(exc)

    if AI_CALLS_PER_HOUR <= 0:            # 0 disables the burst cap
        return
    # Behind Railway/Cloudflare the socket peer is the proxy, so prefer the
    # forwarded chain's first hop. Spoofable, but so is any header, and the
    # alternative is bucketing every visitor together as one proxy IP.
    who = auth_ratelimit.client_ip(request)

    now = time.time()
    recent = [t for t in _ai_calls.get(who, []) if now - t < 3600]
    if len(recent) >= AI_CALLS_PER_HOUR:
        oldest = min(recent)
        wait = int(3600 - (now - oldest))
        _ai_calls[who] = recent
        raise HTTPException(
            status_code=429,
            detail="That is {} assistant messages in an hour from this connection. "
                   "Try again in about {} minutes.".format(
                       AI_CALLS_PER_HOUR, max(1, wait // 60)),
        )
    recent.append(now)
    _ai_calls[who] = recent

    # Keep the dict from growing without bound on a long-lived instance.
    if len(_ai_calls) > 2048:
        for addr in [a for a, hits in _ai_calls.items()
                     if not any(now - t < 3600 for t in hits)]:
            _ai_calls.pop(addr, None)


@app.get("/api/ai-allowance")
async def ai_allowance_state(request: Request) -> Dict[str, Any]:
    """How many assistant messages are left, and what an account would give.

    Exists so the panel can be honest before the click rather than after: a 429
    arriving mid-answer reads as a failure, and the same fact stated in advance
    reads as a limit."""
    # The status /api/health gives, so a key Anthropic refused reads as off here too (it read as on before Phase
    # 10). The model and where its credential comes from are the operator's alone (BUG-052).
    status = _assistant_status()
    if not _operator(request):
        status = ({"enabled": True} if status.get("enabled") else
                  {"enabled": False, "hint": ai.available().get("hint") if not status.get("key_refused") else
                   "Milo cannot answer on this deployment right now. Every other panel works without it."})
    return {"allowance": ai_allowance(request), "ai": status}


# ------------------------------------------------------------------ Guided Investigation (owner's Handoff 10)
#
# "Investigate this company": six fixed steps, one Milo answer each, grounded in what Optic already reads (see
# app/investigation.py). The page runs the steps one at a time; each step's facts are gathered here, its answer
# checked figure by figure, and, for a signed-in reader, the result kept in the library as a draft.

def _investigation_user(request: Request) -> Optional[Dict[str, Any]]:
    try:
        return auth_deps.current_user(request)
    except Exception:                                                # noqa: BLE001 - signed out, said so
        return None


def _investigation_order(raw: Any) -> List[str]:
    """The reader's order: each step once, known ones only, any left out added at the end in the fixed order."""
    out: List[str] = []
    for s in raw if isinstance(raw, list) else []:
        if s in investigation_mod.STEP_IDS and s not in out:
            out.append(s)
    return out + [s for s in investigation_mod.STEP_IDS if s not in out]


def _investigation_facts(step: str, sym: str, level: str, earlier: List[str]) -> Dict[str, Any]:
    """What one step reads, from the calls the Dossier already makes. Each source that fails is said by the step's
    `missing`, never filled from somewhere else."""
    today = session_mod.market_today().isoformat()

    def segments() -> Optional[Dict[str, Any]]:
        try:
            return segments_mod.build(sym)
        except Exception as exc:                                     # noqa: BLE001
            return {"available": False, "reason": "The segment tables could not be read ({}).".format(
                public_errors.public(exc))}

    def figures() -> Dict[str, Any]:
        try:
            return figures_mod.for_ticker(PROVIDER, sym, YF_PROVIDER)
        except Exception as exc:                                     # noqa: BLE001
            return figures_mod.unavailable(sym, "The figures could not be worked out just now ({}).".format(
                public_errors.public(exc)))

    def comps() -> Optional[Dict[str, Any]]:
        try:
            return valuation_service.comps(YF_PROVIDER, sym)
        except Exception as exc:                                     # noqa: BLE001
            return {"available": False, "reason": "The peer comparison could not be read ({}).".format(
                public_errors.public(exc))}

    def events() -> Optional[Dict[str, Any]]:
        try:
            return timeline_mod.cached(YF_PROVIDER, sym, 90, congress_refresh=_timeline_congress_refresh)
        except Exception:                                            # noqa: BLE001
            return None

    if step == "business":
        return investigation_mod.business_facts(sym, YF_PROVIDER, segments())
    if step == "health":
        return investigation_mod.health_facts(sym, figures(), level)
    if step == "segments":
        return investigation_mod.segments_facts(sym, segments())
    if step == "peers":
        return investigation_mod.peer_facts(sym, comps(), today)
    if step == "events":
        return investigation_mod.event_facts(sym, events())
    return investigation_mod.risk_facts(sym, figures(), segments(), events(), comps(), today, earlier, level)


def _investigation_owned(request: Request, item_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    user = auth_deps.require_user(request)
    inv = investigation_mod.load(user["id"], item_id)
    if not inv:
        raise HTTPException(status_code=404, detail="That investigation is not here.")
    return user, inv


@app.get("/api/investigate/{ticker}/plan")
async def investigation_plan(ticker: str, request: Request) -> Dict[str, Any]:
    """What a reader sees before anything runs: the six steps, what each reads, the most it can cost against their
    Milo allowance, the longest it can take, and whether it will be kept. Spends nothing."""
    sym = _brief_symbol(ticker)
    user = _investigation_user(request)
    out = investigation_mod.plan(ai_allowance(request), bool(user))
    status = _assistant_status()
    out.update(ticker=sym, ai={"enabled": bool(status.get("enabled"))}, signed_in=bool(user))
    return out


@app.post("/api/investigate/{ticker}")
async def investigation_start(ticker: str, request: Request,
                              payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """Begin: the reader's order and skips, kept as a draft in the library when signed in. Runs no step."""
    sym = _brief_symbol(ticker)
    order = _investigation_order(payload.get("order"))
    skipped = [s for s in (payload.get("skip") or []) if s in order]
    if len(skipped) >= len(order):
        raise HTTPException(status_code=400, detail="Choose at least one step to run.")
    inv = investigation_mod.new(sym, order, skipped, knowledge_mod.normalise(payload.get("level")))
    user = _investigation_user(request)
    item_id = None
    if user:
        auth_deps.csrf_guard(request)
        limit = auth_store.subscription(user["id"])["limits"]["saved_research"]
        item_id = await _run(investigation_mod.store_new, user["id"], inv, limit)
    note = (None if item_id else "Saved research is full, so this investigation is not kept: leaving this page loses it."
            if user else "Signed out, nothing is kept: leaving this page loses the investigation.")
    return {"investigation": dict(inv, item_id=item_id), "item_id": item_id, "kept": bool(item_id), "note": note,
            "status": investigation_mod.status_of(inv)}


@app.post("/api/investigate/{ticker}/step")
async def investigation_step(ticker: str, request: Request,
                             payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """One step: its facts gathered, one Milo answer asked for (charged like a question), the answer checked figure
    by figure. A step with none of its data asks nothing and costs nothing. A model failure is the step's, said with
    a way to retry; the allowance refusing is a 429 or 401, as for any question."""
    sym = _brief_symbol(ticker)
    step = str(payload.get("step") or "")
    if step not in investigation_mod.STEP_IDS:
        raise HTTPException(status_code=422, detail="step must be one of " + ", ".join(investigation_mod.STEP_IDS))
    item_id = str(payload.get("item_id") or "") or None
    user, inv = (None, None)
    if item_id:
        user, inv = _investigation_owned(request, item_id)
        auth_deps.csrf_guard(request)
        if inv.get("ticker") != sym:
            raise HTTPException(status_code=409, detail="That investigation is about {}.".format(inv.get("ticker")))
    level = knowledge_mod.normalise(payload.get("level") or (inv or {}).get("level"))
    order = (inv or {}).get("order") or _investigation_order(payload.get("order"))
    n = order.index(step) + 1
    total = len(order)
    earlier = payload.get("earlier") if isinstance(payload.get("earlier"), list) else []
    if inv is not None:
        # what the earlier steps could not verify comes from the draft, not from the page
        earlier = [u.get("text") for sid in order[:order.index(step)]
                   for u in ((inv.get("steps") or {}).get(sid) or {}).get("unverified") or [] if u.get("text")]
    started = time.perf_counter()
    gathered = await _run(_investigation_facts, step, sym, level, earlier)
    if not gathered.get("facts"):
        out = investigation_mod.result(step, gathered, None, took=time.perf_counter() - started, no_data=True)
    else:
        _spend_guard(request)
        _count_question(request, "investigation")
        try:
            name = (PROVIDER.quote(sym) or {}).get("name") or sym
        except Exception:                                            # noqa: BLE001
            name = sym
        prompt = investigation_mod.prompt_for(investigation_mod.STEPS[investigation_mod.STEP_IDS.index(step)], n,
                                              total, sym, name, session_mod.market_today().isoformat(), gathered)
        try:
            said = await asyncio.wait_for(_run(investigation_mod.answer, prompt, level),
                                          timeout=investigation_mod.STEP_TIMEOUT + 10)
            out = investigation_mod.result(step, gathered, said, took=time.perf_counter() - started)
        except asyncio.TimeoutError:
            out = investigation_mod.failed(step, "Milo did not finish this step within {} minutes.".format(
                int(investigation_mod.STEP_TIMEOUT // 60)))
        except Exception as exc:                                     # noqa: BLE001 - the step's failure, said
            logging.getLogger("optic").warning("investigation step %s for %s failed: %s", step, sym, exc)
            out = investigation_mod.failed(step, "Milo did not answer this step. " + ai._human_error(exc))
    if inv is not None:
        inv.setdefault("steps", {})[step] = out
        inv["stopped"] = False
        await _run(investigation_mod.store, user["id"], item_id, inv)
    return {"result": out, "status": investigation_mod.status_of(inv) if inv is not None else None}


@app.get("/api/investigate/item/{item_id}")
async def investigation_get(item_id: str, request: Request) -> Dict[str, Any]:
    """One kept investigation, its steps' results as they finished, for resuming or reading."""
    _, inv = _investigation_owned(request, item_id)
    return {"investigation": inv, "status": investigation_mod.status_of(inv)}


@app.patch("/api/investigate/item/{item_id}")
async def investigation_update(item_id: str, request: Request,
                               payload: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
    """The reader's changes: the summary's text per step, notes, a name, a step skipped or brought back, stopped,
    or saved (status "saved"). The facts and their sources are never edited."""
    user, inv = _investigation_owned(request, item_id)
    auth_deps.csrf_guard(request)
    edits = payload.get("edits")
    if isinstance(edits, dict):
        for sid, text in edits.items():
            if sid in investigation_mod.STEP_IDS:
                text = str(text or "").strip()[:8000]
                if text:
                    inv.setdefault("edits", {})[sid] = text
                else:
                    inv.setdefault("edits", {}).pop(sid, None)
    if "notes" in payload:
        inv["notes"] = str(payload.get("notes") or "").strip()[:8000]
    if payload.get("name"):
        inv["name"] = re.sub(r"\s+", " ", str(payload["name"])).strip()[:120]
    if isinstance(payload.get("skip"), list):
        inv["skipped"] = [s for s in payload["skip"] if s in (inv.get("order") or [])]
    if "stopped" in payload:
        inv["stopped"] = bool(payload.get("stopped"))
    if payload.get("status") in ("draft", "saved"):
        inv["status"] = payload["status"]
    await _run(investigation_mod.store, user["id"], item_id, inv)
    return {"investigation": investigation_mod.load(user["id"], item_id), "status": investigation_mod.status_of(inv)}


@app.get("/api/knowledge/modes")
async def knowledge_modes() -> Dict[str, Any]:
    """The knowledge levels, and what each one changes.

    Published rather than hardcoded in the client so the selector's promise and
    the behaviour come from one place. A menu claiming to change density while
    the density table disagreed would be a split nothing reports.
    """
    return knowledge_mod.catalogue()


# ------------------------------------------------------------- Milo's tools
#
# What Milo can look up itself (app/milo_tools.py): each runner calls the same builder the terminal's
# own view uses, so a figure Milo quotes is the figure the tab shows for the same symbol and moment.
# Reads only. The one reader-specific tool reads the asking reader's own stored lists from their
# session, by their id; there is no input that names a reader.
_LEVEL_SPANS = {"day": "3m", "swing": "6m", "long": "2y", "both": "2y"}


def _tool_quote(ticker: str) -> Dict[str, Any]:
    q = PROVIDER.quote(ticker)
    if not isinstance(q, dict) or q.get("price") is None:
        return {"status": "not_found", "error": "No quote for {}: not a symbol the feed knows, or the feed "
                                                "returned nothing.".format(ticker)}
    return milo_tools.compact_quote(q)


def _tool_options(ticker: str, expiries: Optional[List[str]] = None) -> Dict[str, Any]:
    # Four expiries, as the Options tab asks for them (loadSwing: max_expiries=4), so the gamma, walls
    # and flow Milo quotes are the tab's for the same moment.
    try:
        snap = _swing_snapshot(ticker, expiries, 4, False)
    except HTTPException as exc:
        # an unknown symbol: said as "not found", not as a source that failed this time (post-demo Phase 08)
        if exc.status_code == 404:
            return {"status": "not_found", "error": "Optic has no option chain for {}: {}".format(ticker, exc.detail)}
        raise
    if not isinstance(snap, dict) or not (snap.get("quote") or {}).get("price"):
        return {"status": "not_found", "error": "No quote or chain for {}.".format(ticker)}
    return milo_tools.compact_options(snap)


def _tool_levels(ticker: str, timeframe: str) -> Dict[str, Any]:
    df = YF_PROVIDER.history(ticker, period="5y", interval="1d")
    if df is None or len(df) == 0:
        return {"status": "not_found", "error": "No daily history for {}.".format(ticker)}
    block = take_chart_mod.for_context(take_chart_mod.build(df, _LEVEL_SPANS[timeframe]), ticker)
    tech = technicals.analyse(df.tail(320))
    keep = {k: v for k, v in (tech or {}).items()
            if k in ("trend", "moving_averages", "rsi", "macd", "atr", "atr_pct", "relative_volume", "summary")}
    return milo_tools.compact_levels(block, keep or None)


def _tool_fundamentals(ticker: str) -> Dict[str, Any]:
    try:
        news_read = news_mod.analyse(YF_PROVIDER, ticker)
    except Exception:                                               # noqa: BLE001 - best effort, as the tab
        news_read = None
    holding = longterm.analyse_holding(PROVIDER, ticker, news_read)
    if isinstance(holding, dict) and holding.get("error") and not holding.get("price"):
        # no price history: said as not found, not as an "ok" result around an error (post-demo Phase 08)
        return {"status": "not_found", "error": "Optic's long-term model has nothing for {}: {}.".format(ticker, holding["error"])}
    # the statements' columns are the feed's month ends: Milo gets the filings' dates for them (F04, 2026-11-30)
    try:
        cal = milo_data.calendar_via(YF_PROVIDER)(ticker)
    except Exception:                                               # noqa: BLE001 - no filings: no dates
        cal = None
    if isinstance(holding, dict) and isinstance(holding.get("revenue_multiple"), dict):
        holding = dict(holding, revenue_multiple=copy.deepcopy(holding["revenue_multiple"]))   # the page's copy keeps its keys
        milo_data.source_dated_fundamentals({"holding": holding}, cal)
    return milo_tools.with_figures(milo_tools.compact_generic(
        "Optic's long-term model (Yahoo Finance prices and statements, SEC filings)",
        {"holding": holding, "close_defence": defence_mod.for_longterm(holding)},
        datetime.now(timezone.utc).isoformat()), _tool_figures(ticker))


def _tool_figures(ticker: str) -> Dict[str, Any]:
    """The figure registry's values for a tool result (app/figures): the numbers the Dossier prints, each with its
    period and source, which Milo quotes and the sources under its answer link to (owner's Handoff 1)."""
    try:
        return figures_mod.compact(figures_mod.for_ticker(PROVIDER, ticker, YF_PROVIDER))
    except Exception as exc:                                        # noqa: BLE001 - the tool answers without them
        logging.getLogger("uvicorn.error").info("figures for Milo, %s: %s", ticker, exc)
        return {}


def _tool_valuation(ticker: str) -> Dict[str, Any]:
    out = valuation_service.clean(valuation_service.build(YF_PROVIDER, ticker))
    if not out.get("available", True):
        return {"status": "unavailable", "error": out.get("reason") or "The fair-value model does not run for "
                                                                    "{} (missing filings).".format(ticker)}
    return milo_tools.with_figures(milo_tools.compact_valuation(out), _tool_figures(ticker))


def _tool_earnings(ticker: str) -> Dict[str, Any]:
    quote = PROVIDER.quote(ticker)
    out = earnings_mod.analyse(PROVIDER, YF_PROVIDER, ticker, quote, rate=_rate())
    try:
        cal = milo_data.calendar_via(YF_PROVIDER)(ticker)
    except Exception:                                               # noqa: BLE001 - no filings: no dates
        cal = None
    out = milo_data.source_dated_earnings(copy.deepcopy(out), cal)   # a copy: the page's cached panel keeps its keys
    return milo_tools.compact_generic(
        "Optic's earnings panel (Yahoo Finance estimates and history, the delayed option chain)", out,
        datetime.now(timezone.utc).isoformat())


def _tool_news(ticker: str) -> Dict[str, Any]:
    return milo_tools.compact_news(news_mod.analyse(YF_PROVIDER, ticker, 12))


def _tool_market() -> Dict[str, Any]:
    block = _market_block(brief_mod.state(YF_PROVIDER, None, False))
    if not block:
        return {"status": "unavailable", "error": "The daily brief is not built yet."}
    out = milo_tools.compact_generic("Optic's daily brief (Yahoo Finance index, sector and macro data)", block,
                                     block.get("as_of"))
    if block.get("stale"):          # at the top, where the result's `meta` reads it
        out["stale"], out["stale_note"] = True, block.get("stale_note")
    return out


def _tool_compare(tickers: List[str]) -> Dict[str, Any]:
    payload = _compare_payload(tickers)
    # each row's registry figures leave the rows for the result's own `figures`, compacted, so the comparison's
    # forward P/E reaches Milo once, with its period and source, and is not trimmed away with a long row
    figs: Dict[str, Any] = {}
    for row in payload.get("rows") or []:
        block = {"ticker": row.get("ticker"), "figures": row.pop("figures", None) or {}}
        figs.update(figures_mod.compact(block))
    return milo_tools.with_figures(milo_tools.compact_generic("Optic's Compare view", payload), figs)


def _tool_assessment(ticker: str, mode: str) -> Dict[str, Any]:
    out = research_service.build(PROVIDER, YF_PROVIDER, ticker, mode, rate=_rate())
    routing = {"mode": mode, "source": "tool", "depth": "full", "why": "Looked up by Milo for this question."}
    return milo_tools.with_figures(
        milo_tools.compact_generic("Optic's research framework (deterministic rules, no model call)",
                                   research_milo.compact(out, routing)), _tool_figures(ticker))


def _tool_screen(request: str) -> Dict[str, Any]:
    # The screen's own reading only: the paid fallback the Scan box uses for leftover words is skipped,
    # and those words are named instead.
    reading = scan_request_mod.read(request)
    filters, states = reading.get("filters") or [], reading.get("states") or []
    if not filters and not states:
        return {"status": "ok", "understood": [], "unread": reading.get("leftover"),
                "note": "None of the request could be read as one of the screener's filters."}
    res = screener_mod.run(_cached_ranking(), filters=filters, states=states,
                           sort=reading.get("sort") or "score", direction=reading.get("direction") or "desc")
    return milo_tools.compact_generic("Optic's screener over its ranked universe", {
        "understood": reading.get("understood"), "unread": reading.get("leftover"), "result": res})


# What each part of get_my_portfolio may drop, least needed first, to fit the
# result budget (milo_tools.shrink never truncates silently: it names what it
# left out). Measured 2026-10-15: the summary is ~17k characters at 60 holdings.
PORTFOLIO_TOOL_LIMIT = 26_000
PORTFOLIO_TOOL_OPTIONAL = {
    "summary": [("calculated", "price_checks"), ("calculated", "allocation", "by_account"),
                ("calculated", "changes_since_previous_sync")],
    "exposure": [("currency",), ("issuer_country",), ("asset_class",), ("etfs",)],
    "events": [("theses",), ("desk",)],
    "performance": [("series",), ("definitions",), ("attribution", "rows")],
    "scorecard": [("definitions",)],
    "options": [("units",)],
    "briefing": [("upcoming",), ("drivers",)],
}


def _milo_portfolio(user: Optional[Dict[str, Any]], part: str, scope: Optional[List[str]]) -> Dict[str, Any]:
    """The reader's own portfolio for the get_my_portfolio tool. `user` is
    bound when the toolbox is built; nothing the model sends names a reader."""
    if not user:
        return {"status": "ok", "signed_in": False, "linked": False,
                "note": "The reader is not signed in, so no linked brokerage can be read."}
    if not brokerage_service.open_to(user):
        return {"status": "unavailable", "reason": brokerage_service.NOT_SWITCHED_ON}
    if not brokerage_store.link(user["id"]) or not brokerage_store.accounts(user["id"]):
        return {"status": "ok", "signed_in": True, "linked": False,
                "note": "No brokerage is linked to this account. Linking is on the Brokerage page."}
    if part == "summary":
        data = brokerage_service.milo_context(user, account_ids=scope, **brokerage_routes.LOOKUPS) or {}
    elif part == "exposure":
        data = brokerage_workspace.exposure(user, scope)
    elif part == "events":
        full = brokerage_workspace.events_research(user, scope)
        data = {"calendar": full.get("calendar"), "desk": full.get("desk"),
                "theses": [{k: t.get(k) for k in ("symbol", "held", "why", "horizon", "assumptions", "reassess_if",
                                                  "risks", "catalysts", "saved_at", "developments")}
                           for t in (full.get("theses") or {}).get("theses") or []]}
    elif part == "performance":
        data = brokerage_workspace.performance(user, scope)
    elif part == "scorecard":
        data = brokerage_workspace.scorecard(user, scope)
    elif part == "options":
        data = brokerage_workspace.options_risk(user, scope)
    else:
        data = brokerage_workspace.briefing(user, scope)
    out = {"status": "ok", "signed_in": True, "linked": True, "part": part,
           "source": "The reader's linked brokerage (read-only) and Optic's calculations on it",
           "rules": "Broker facts, market data and Optic's calculations are labelled in the data; keep them "
                    "apart, repeat limitations that matter, never advise a trade.", "data": data}
    optional = [("data",) + path for path in PORTFOLIO_TOOL_OPTIONAL.get(part, [])]
    return milo_tools.shrink(out, optional, limit=PORTFOLIO_TOOL_LIMIT)


def _milo_toolbox(request: Request, context: Optional[Dict[str, Any]] = None,
                  history: Optional[List[Dict[str, Any]]] = None) -> milo_tools.Toolbox:
    """The tools for one answer, bound to the asking reader for the tools that are theirs.

    The portfolio tool follows the CONTEXT block's rule (`_with_linked_portfolio`):
    offered only from the Brokerage page or in a thread where the reader asked
    about their own portfolio, and never with Milo set to the market only or to
    no context. Offered everywhere, it let the model add the owner's weights to
    a Compare answer about two public stocks (live, 2026-10-27), so the
    instruction in its description was not enough of a fence."""
    try:
        user = auth_deps.current_user(request)
    except Exception as exc:                                        # noqa: BLE001 - as _spend_guard
        # The accounts database being unavailable must not take the answer with it: the reader is a
        # guest for this one tool, and every other tool works.
        logging.getLogger("uvicorn.error").warning("milo tools: no account lookup: %s", type(exc).__name__)
        user, lookup_failed = None, True
    else:
        lookup_failed = False
    unread = {"status": "unavailable", "error": ("The accounts database could not be read just now, so the reader's "
                                                 "saved data is unavailable this time. Do not say they are signed out.")}

    def watchlists() -> Dict[str, Any]:
        if lookup_failed:
            return dict(unread)
        if not user:
            return {"status": "ok", "signed_in": False,
                    "note": "The reader is not signed in, so no watchlists are stored for them; any list in "
                            "this browser arrives with the question."}
        lists = [account_mod._list_payload(w) for w in account_mod._lists_for(user["id"])]
        return milo_tools.fit({"status": "ok", "signed_in": True, "source": "The reader's saved watchlists",
                               "watchlists": [{"name": w.get("name"), "symbols": w.get("symbols") or []} for w in lists]})

    focus = (context or {}).get("focus") if isinstance((context or {}).get("focus"), dict) else {}
    raw_scope = (context or {}).get("brokerage_scope")
    scope = [str(a)[:64] for a in raw_scope][:20] if isinstance(raw_scope, list) else None

    def portfolio(part: str) -> Dict[str, Any]:
        return dict(unread) if lookup_failed else _milo_portfolio(user, part, scope)

    runners = {
        "get_quote": _tool_quote, "get_options": _tool_options, "get_chart_levels": _tool_levels,
        "get_fundamentals": _tool_fundamentals, "get_valuation": _tool_valuation, "get_earnings": _tool_earnings,
        "get_news": _tool_news, "get_market": _tool_market, "compare": _tool_compare,
        "get_assessment": _tool_assessment, "screen_stocks": _tool_screen, "get_my_watchlists": watchlists,
        "get_my_portfolio": portfolio,
        # the symbol directory, price history, SEC filings and reported results: what Optic already reads for its
        # pages (post-demo Phase 08, from the milo-upgrade branch's 795a766)
        **milo_data.runners(PROVIDER, YF_PROVIDER),
    }
    # a turn that is not a dict is skipped, as `_personal_blocks_for` skips it (BUG-189): here it raised after the
    # question was charged and the stream ended with neither an error nor an answer (Phase 12 red team, MRT-08)
    if focus.get("scope") in ("none", "market") or not (
            focus.get("view") == "brokerage" or any(_asks_about_own_portfolio(t) for t in (history or [])
                                                    if isinstance(t, dict) and t.get("role") != "assistant")):
        runners.pop("get_my_portfolio")
    # Round three: only the tools this screen allows (milo_tools.SCREEN_TOOLS); a tool outside the list is never
    # offered, and Toolbox.run refuses it if a model names it anyway
    allowed = set(milo_tools.allowed_for(ai.screen_of(context)))
    runners = {k: v for k, v in runners.items() if k in allowed}
    return milo_tools.Toolbox(runners=runners)


# Narrowed after review (M5): a bare "earnings" or "sync" sent a reader's
# holdings to the model for questions that were about a company, not them.
# Narrowed again 2026-10-27: bare "position", "exposure", "concentrated",
# "allocation" and "I hold" matched company questions too. "Position setup" is
# a Compare horizon, and Compare's own drafted question carries it, so every
# comparison a linked reader sent attached their whole portfolio (seen live: a
# Compare answer quoted the owner's MSFT weight and tech share). Only the
# reader's own ownership counts now: "my holdings", "what do I own", "how
# exposed am I", "affects me".
_MINE_NOUNS = (r"portfolios?|positions?|holdings?|accounts?|brokerage|stocks|shares|options|book|cash|money|"
               r"exposure|allocation|weights?|weighting|returns?|performance|gains?|losses|dividends")
_LINKED_WORDS = re.compile(
    r"\b(?:my|our)\s+(?:[\w-]+\s+)?(?:" + _MINE_NOUNS + r")\b"   # one word between: "my tech exposure"
    r"|\b(?:do|did) (?:i|we) (?:own|hold)\b"
    r"|(?<!should )(?<!would )(?<!could )\b(?:i|we) (?:own|hold|bought|sold)\b"
    r"|\b(?:affects?|hits?|hurts?|touch(?:es)?) (?:me|us)\b"
    r"|\b(?:am i|are we) (?:exposed|concentrated|diversified|overweight|underweight)\b"
    r"|\b(?:exposed|concentrated|diversified|overweight|underweight) (?:am i|are we)\b"
    r"|\blast sync\b|\bsince (?:my|the) last\b", re.I)


def _asks_about_own_portfolio(turn: Optional[Dict[str, Any]]) -> bool:
    return bool(turn and _LINKED_WORDS.search(str(turn.get("content") or "")))

# Context keys only the server writes: the reader's linked brokerage, read from
# their own session. The model trusts `brokerage_portfolio` as the reader's real
# accounts, so a browser-sent copy (stale or forged) is dropped before anything
# reads the context.
_LINKED_KEYS = ("brokerage_portfolio", "brokerage_linked")
# The other keys only the server writes (Phase 12 red team, MRT-05). Milo is told each is Optic's own retrieval
# ("Loaded for your question", "Sources Milo read", the screener's list, the daily brief), and the panel lists them
# as such, so a browser copy let a page present forged figures as Optic's. No v2 or Classic page sends one
# (checked 2026-11-02); `framework` and `track_record` are page data and stay.
_SERVER_KEYS = _LINKED_KEYS + ("auto_loaded", "auto_load_skipped", "question_named", "research", "cash_flow", "chart_levels",
                               "screen_candidates", "market", "portfolio_summary")


def _without_linked_keys(context: Any) -> Any:
    if isinstance(context, dict) and any(k in context for k in _SERVER_KEYS):
        return {k: v for k, v in context.items() if k not in _SERVER_KEYS}
    return context


async def _with_linked_portfolio(request: Request, history: List[Dict[str, Any]],
                                 context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The signed-in reader's linked brokerage portfolio, when the question is
    about it or they asked from the Brokerage page.

    Built on the server from the caller's own session: the browser cannot send
    a portfolio, name another reader's, or widen this. It reaches Milo through
    the CONTEXT turn, which stays first in the thread through every round of
    the tool loop (ai.stream_chat). get_my_portfolio can fetch it too, and is
    offered under the same rule (`_milo_toolbox`), so the model cannot pull
    holdings into a question that was not about them. The context budget
    keeps it ahead of everything else (ai._ORDER_BASE)."""
    context = _without_linked_keys(context)
    focus = (context or {}).get("focus") if isinstance((context or {}).get("focus"), dict) else {}
    if focus.get("scope") in ("none", "market"):
        return context
    try:
        user = auth_deps.current_user(request)
    except (sqlite3.Error, OSError):
        return context
    if not user or not brokerage_service.open_to(user):
        return context
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    asked = _asks_about_own_portfolio(last)
    try:
        linked = bool(brokerage_store.link(user["id"]) and brokerage_store.accounts(user["id"]))
    except (sqlite3.Error, OSError):
        return context
    if not linked:
        return context
    if not asked and focus.get("view") != "brokerage":
        # Say that something is linked without sending it, so Milo does not
        # tell a linked reader they have nothing linked.
        return dict({"brokerage_linked": True}, **(context or {}))
    try:
        raw_scope = (context or {}).get("brokerage_scope")
        scope = [str(a)[:64] for a in raw_scope][:20] if isinstance(raw_scope, list) else None
        block = await _run(brokerage_service.milo_context, user, account_ids=scope, **brokerage_routes.LOOKUPS)
    except Exception as exc:                                      # noqa: BLE001
        logging.getLogger("uvicorn.error").warning("linked portfolio context skipped: %s",
                                                   type(exc).__name__)
        return context
    if not block:
        return dict({"brokerage_linked": True}, **(context or {}))
    return dict({"brokerage_portfolio": block, "brokerage_linked": True}, **(context or {}))


@app.post("/api/chat")
async def chat(request: Request,
               payload: Dict[str, Any] = Body(...)) -> StreamingResponse:
    """Streaming assistant.

    Send {messages: [{role, content}], context: {...}, attachments: [...]}.
    Attachments are {name, media_type, data} with base64 data; they are passed
    straight through to the model and never written to disk.
    """
    started = time.perf_counter()
    too_long = ai.question_too_long(ai.newest_turn(payload.get("messages")))
    if too_long:
        raise HTTPException(status_code=413, detail=too_long)      # before the allowance is charged (BUG-112)
    _spend_guard(request)
    _count_question(request, "chat", payload)
    history = payload.get("messages") or []
    context = payload.get("context")
    use_web = bool(payload.get("web"))
    attachments = payload.get("attachments")
    persona = str(payload.get("persona") or "")
    if not persona:
        # a page that sent no stance: the signed-in reader's kept one (round three, user_preferences.milo_stance)
        try:
            who = auth_deps.current_user(request)
            persona = (auth_store.round_three_preferences(who["id"])["milo_stance"] if who else None) or ""
        except Exception:                                           # noqa: BLE001 - the stance is not worth a failure
            persona = ""
    persona = persona or ai.DEFAULT_PERSONA
    # The level and the lens are separate axes and arrive separately. Both are
    # normalised rather than trusted: they come from localStorage, which the
    # reader can edit, and an unknown value has to answer with something.
    mode = knowledge_mod.normalise(payload.get("mode"))
    # The third axis (2026-10-12): the timeframe the reader is deciding about.
    # Normalised the same way; words in the question override it per answer.
    horizon = horizon_mod.normalise(payload.get("horizon"))

    async def answer() -> Any:
        # The response starts at once and says what is happening (post-demo Phase 07): gathering the page's figures
        # took the reader's whole wait before, behind "Sending your question", with nothing coming back at all.
        # A failure here is an error event, since the response has begun.
        yield ai._sse("status", {"state": "gathering"})
        # Let that line out before the context work starts: parts of it run on the event loop before their first
        # await, and the line sat behind them, reaching the browser with the context at about 85 ms instead of 25
        # (Phase 07 measurement). The blocking itself is Phase 10's (BUG-113).
        await asyncio.sleep(0.005)
        # A context the server cannot read (not an object) is treated as one that failed to gather, below
        readable = context is None or isinstance(context, dict)
        trimmed, left = _personal_blocks_for(history, ai.normalize_focus(context) if readable else None)
        if left:
            yield ai._sse("attachments", {"problems": ["{}, since the question is not about it".format(x) for x in left]})
        try:
            if not readable:
                raise ValueError("the page context is not an object")
            ctx = await _chat_context(request, history, trimmed, horizon, attachments)
        except Exception as exc:                                            # noqa: BLE001 - said to the reader
            # Handoff 6: the answer goes ahead in general mode, with no ticker (never a guessed one), and the
            # context event below tells the panel to say the page's context was unavailable. It used to end here
            # with "Milo could not gather the figures", the question already counted.
            logging.getLogger("uvicorn.error").warning("chat context failed, answering without it: %s: %s",
                                                       type(exc).__name__, exc)
            ctx = ai.unavailable_context(context)
        # An Explain press (Handoff 7) explains at the reader's level: its definition is the one for that level
        if isinstance(ctx, dict) and isinstance(ctx.get("indicator_explain"), dict):
            ctx = dict(ctx, indicator_explain=dict(ctx["indicator_explain"], level=mode))
        # What this answer is for (ticker, timeframe, indicators, Dossier tab), as Milo is told it: the panel shows
        # it above the answer and keeps it with the conversation
        yield ai._sse("context", ai.context_used(ctx))
        box = _milo_toolbox(request, ctx, history)
        # The account ids the Brokerage page scoped the question to are a filter the server has applied, by the
        # reader's own accounts, to the block and the tool; the model needs neither the ids nor the list (Phase 12,
        # MRT-09: sensitive-field minimisation). They were sent to the model provider with every Brokerage question.
        if isinstance(ctx, dict) and "brokerage_scope" in ctx:
            ctx = {k: v for k, v in ctx.items() if k != "brokerage_scope"}
        async for chunk in ai.stream_chat(history, context=ctx, use_web=use_web,
                                          attachments=attachments, persona=persona, mode=mode,
                                          horizon=horizon, toolbox=box, started=started):
            yield chunk

    return StreamingResponse(
        answer(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# The reader's own blocks from the page they asked on: a watchlist's rows, a paper book and its journal, a retirement
# plan. They went with every question asked there, whatever it was about, so "What is a P/E ratio?" from the Watchlist
# sent the whole list to the model provider (BUG-071, Phase 10). Now only with a question about the reader's own
# things; the test is wide on purpose, since leaving a block out by mistake costs an answer about the reader's list.
_PERSONAL_BLOCKS = {"watchlist": "the list on this page", "reader_watchlist": "your watchlist",
                    "reader_holdings": "your paper book", "journal": "your trade journal", "roth": "your retirement plan"}
_ABOUT_THE_READERS = re.compile(
    r"\b(?:my|mine|our|ours|these|those|here|watch\s?list|list|portfolio|positions?|holdings?|book|paper|trades?|"
    r"plan|retirement|roth|ira|allocation|journal|contribut\w*|this (?:list|book|plan|page|account)|"
    r"(?:am|did|do|should|have|can|could|would) i|i (?:own|hold|have|had|bought|sold|traded|made|lost))\b", re.I)


def _personal_blocks_for(history: List[Dict[str, Any]], context: Optional[Dict[str, Any]]
                         ) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """The context without the reader's own blocks when the question is not about them, and what was left out."""
    if not isinstance(context, dict):
        return context, []
    present = [k for k in _PERSONAL_BLOCKS if context.get(k)]
    # a turn that is not a dict is skipped, not read: it raised here, outside the answer's try, after the question
    # was counted (BUG-189, Phase 11)
    last = next((t for t in reversed(history or []) if isinstance(t, dict) and t.get("role") != "assistant"), None)
    content = (last or {}).get("content")
    if not present or _ABOUT_THE_READERS.search(content if isinstance(content, str) else ""):
        return context, []
    return {k: v for k, v in context.items() if k not in present}, [_PERSONAL_BLOCKS[k] for k in present]


def _without_unknown_page_symbol(context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The page's symbol out of Milo's context when it names no company (Handoff 3): the v2 page never sends one, as a
    not-found page has no symbol; a request that does gets its figures gathered for nothing, so nothing is gathered."""
    if not isinstance(context, dict):
        return context
    focus = context.get("focus") if isinstance(context.get("focus"), dict) else None
    sym = str((focus or {}).get("ticker") or context.get("ticker") or "").upper()
    if not sym or symbol_check_mod.check(sym, loaded_only=True)["status"] not in symbol_check_mod.REFUSED:
        return context
    out = dict(context)
    out.pop("ticker", None)
    if focus is not None:
        out["focus"] = dict(focus, ticker=None)
    out["page_symbol_note"] = ("The page named {}, which is not a company in Optic's symbol directory and no quote "
                               "source trades: say that no data is available for it.".format(symbol_check_mod.shown(sym)))
    return out


async def _chat_context(request: Request, history: List[Dict[str, Any]], context: Optional[Dict[str, Any]],
                        horizon: str, attachments: Any) -> Optional[Dict[str, Any]]:
    """The CONTEXT block for one Milo answer: the page's figures, with what the question needs added."""
    context = await _run(_without_unknown_page_symbol, _without_linked_keys(context))
    # An Explain press on a chart indicator (Handoff 7) is answered from the chart's own reading and Optic's definition
    # of it: nothing is looked up for it (no named symbols, no market read, no research pack, framework or levels)
    if ai.explain_reading(context):
        linked = await _with_linked_portfolio(request, history, context)
        if isinstance(linked, dict):
            context = dict(context or {}, **{k: linked[k] for k in _LINKED_KEYS if k in linked})
        return context
    context = await _augment_chat_context(history, context)
    last = next((t for t in reversed(history or []) if t.get("role") != "assistant"), None)
    if _is_definition((last or {}).get("content") or "", context):
        # A plain definition needs no research pack, framework or chart levels: they fetched a company's filings
        # and figures, or the macro series, before the model could start, 0.5 to 5.9 s on the local server for
        # "What is the difference between a stock and a bond?" (post-demo Phase 08). The page's own figures and
        # every tool stay, so a definition can still use the page's numbers as its example. Whether the reader
        # has a linked portfolio is still said (one lookup, nothing attached unless the question is theirs).
        if ((context or {}).get("focus") or {}).get("scope") != "none":
            linked = await _with_linked_portfolio(request, history, context)
            if isinstance(linked, dict):
                context = dict(context or {}, **{k: linked[k] for k in _LINKED_KEYS if k in linked})
        return context
    if ((context or {}).get("focus") or {}).get("scope") != "none":
        # Side by side: the research pack and the framework read different
        # sources and neither needs the other's answer, so the slower of the
        # two (not their sum) is what the reader waits for. The linked
        # portfolio too: its sector and earnings lookups run per holding.
        researched, framed, levelled, linked, cashed = await asyncio.gather(
            _with_research(history, context, horizon),
            _with_framework(history, context, horizon, attachments),
            _with_take_levels(history, context, horizon),
            _with_linked_portfolio(request, history, context),
            _with_cash_flow(history, context))
        context = researched
        if isinstance(cashed, dict) and "cash_flow" in cashed:
            context = dict(context or {}, cash_flow=cashed["cash_flow"])
        if isinstance(framed, dict) and "framework" in framed:
            context = dict(context or {}, framework=framed["framework"])
        if isinstance(levelled, dict) and "chart_levels" in levelled:
            context = dict(context or {}, chart_levels=levelled["chart_levels"])
        if isinstance(linked, dict):
            context = dict(context or {}, **{k: linked[k] for k in _LINKED_KEYS if k in linked})
    return context


# A plain definition (post-demo Phase 08): the rule lives in app/knowledge.py since round two (2026-11-24), because
# Milo's answer length for a definition is held there too (knowledge.definition_ceiling).
def _is_definition(question: str, context: Optional[Dict[str, Any]]) -> bool:
    return knowledge_mod.is_definition(question, context)


@app.post("/api/research")
async def research(request: Request,
                   payload: Dict[str, Any] = Body(...)) -> StreamingResponse:
    """Streaming live web research for a ticker or macro question."""
    too_long = ai.question_too_long(payload.get("question"))
    if too_long:
        raise HTTPException(status_code=413, detail=too_long)      # before the allowance is charged (BUG-112)
    _spend_guard(request)
    _count_question(request, "research", payload)
    ticker = (payload.get("ticker") or "").upper()
    question = payload.get("question")
    # Research is about a company or the market, never the reader's accounts. The reader's own blocks (a paper book,
    # a journal, a retirement plan) go only with a question about them, as in chat (BUG-071); deep research sent them
    # with every question, to the model and its web searches (Phase 12 red team, MRT-04).
    context, _ = _personal_blocks_for([{"role": "user", "content": str(question or "")}],
                                      _without_linked_keys(payload.get("context")))
    if not ticker and not question:
        raise HTTPException(status_code=400, detail="Provide a ticker or a question.")
    # the reader's knowledge level, as chat takes it (Phase 05)
    mode = knowledge_mod.normalise(payload.get("mode"))
    return StreamingResponse(
        ai.deep_research(ticker, question=question, context=context, mode=mode),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ------------------------------------------------------------------ accounts
#
# Registered here, above the static mount and below everything else. Starlette
# matches routes in registration order and the mount at "/" swallows every path
# after it, so a router added below that line answers nothing at all.
app.include_router(auth_routes.router)
# Round three (Pass 3): each workstream's routes in its own module
app.include_router(investor_routes.router)
app.include_router(chart_routes.router)
app.include_router(milo_routes.router)
app.include_router(legal_text.router)
app.include_router(alerts_mod.router)
app.include_router(account_mod.router)
app.include_router(library_mod.router)
from . import layouts as layouts_mod  # noqa: E402 - named layouts on the account (Pass 2)
app.include_router(layouts_mod.router)
app.include_router(valuation_store.router)
app.include_router(billing_mod.router)
app.include_router(brokerage_routes.router)
app.include_router(brokerage_ws_routes.router)


def _broker_price(sym: str) -> Optional[float]:
    return (YF_PROVIDER.quote(sym) or {}).get("price")


def _fx_to_usd(ccy: str) -> Optional[float]:
    return (YF_PROVIDER.quote("{}USD=X".format(ccy.upper())) or {}).get("price")


# The portfolio overview's outside lookups, all cached in the provider: a
# sector from the profile, the next earnings date, Optic's own delayed quote
# for the price check, and an exchange rate.
brokerage_routes.set_lookups(
    sector_of=lambda s: (YF_PROVIDER.profile(s) or {}).get("sector"),
    industry_of=lambda s: (YF_PROVIDER.profile(s) or {}).get("industry"),
    earnings_of=YF_PROVIDER.earnings_date,
    optic_price=_broker_price,
    fx_to_usd=_fx_to_usd,
)


# ------------------------------------------------- brokerage workspace lookups
#
# Market data the Brokerage workspace reads, all through providers that cache
# per symbol and are shared by every reader (quotes 30-60s, calendars 1h,
# profiles and dividends 6-24h, fund holdings 7 days on disk). The workspace
# bounds how many symbols each section asks about.


def _ws_earnings_calendar(sym: str) -> Optional[Dict[str, Any]]:
    cal = YF_PROVIDER.earnings_calendar(sym) or {}
    dates = cal.get("dates") or []
    # The coming report's own time is not known (the feed's time on an upcoming
    # row is a placeholder); the company's habit from its last reports is.
    past = [r for r in (YF_PROVIDER.earnings_history(sym, limit=6) or [])
            if r.get("eps_reported") is not None and r.get("timing")][:4]
    usual = ({"timing": past[0]["timing"], "count": len(past)}
             if len(past) >= 3 and len({r["timing"] for r in past}) == 1 else None)
    return {"dates": dates, "confirmed": bool(cal.get("confirmed")), "timing": None, "usual_timing": usual}


def _ws_dividend(sym: str) -> Optional[Dict[str, Any]]:
    ex = _ex_dividend(sym)
    if not ex:
        return None
    acts = extras_mod.corporate_actions(YF_PROVIDER, sym) or {}
    last = (acts.get("dividends") or [])[-1:] or [{}]
    return {"ex_date": ex, "last_amount": last[0].get("amount"), "currency": None}


def _latest_print(q: Dict[str, Any]) -> Dict[str, Any]:
    """The newest of a symbol's regular, pre-market and after-hours prints, for the Brokerage workspace
    (owner, 2026-10-20: "reprice it before and after market hours too").

    The day's change is measured from the close before the session the print belongs to: an after-hours
    print against the previous close, like the regular price it follows; a pre-market print of a new day
    against the last regular close, which Yahoo still reports as the price until the open."""
    def at(iso: Any) -> Optional[datetime]:
        try:
            return datetime.fromisoformat(str(iso).replace("Z", "+00:00")) if iso else None
        except ValueError:
            return None
    price, prev, reg_t = q.get("price"), q.get("prev_close"), at(q.get("regular_market_time"))
    session, when = "regular", reg_t
    for name, p, t in (("pre", q.get("pre_market_price"), at(q.get("pre_market_time"))),
                       ("post", q.get("post_market_price"), at(q.get("post_market_time")))):
        if p and t and (when is None or t > when):
            session, when, price = name, t, p
    base = prev
    if session != "regular" and reg_t and when and when.astimezone(session_mod.ET).date() > reg_t.astimezone(session_mod.ET).date():
        base = q.get("price")
    change_pct = q.get("change_pct") if session == "regular" else (
        (float(price) / float(base) - 1.0) * 100.0 if price and base else None)
    stamp = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when and when.tzinfo else q.get("regular_market_time")
    return {"price": price, "prev_close": base, "change_pct": change_pct, "session": session, "as_of": stamp,
            "market_time": stamp, "trade_time": stamp}


def _ws_quotes(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    got = YF_PROVIDER.session_quotes(list(symbols)) or {}
    return {s: dict(_latest_print(q), delayed_minutes=q.get("delayed_minutes"), market_state=q.get("market_state"),
                    exchange=q.get("exchange"), source="Yahoo Finance") for s, q in got.items()}


def _ws_closes(symbols: List[str], period: str = "1y") -> Dict[str, List[List[Any]]]:
    frames = YF_PROVIDER.batch_history(sorted(set(symbols)), period=period) or {}
    out = {}
    for sym, df in frames.items():
        try:
            out[sym] = [[str(idx.date()), float(v)] for idx, v in df["Close"].dropna().items()]
        except Exception:                                       # noqa: BLE001
            continue
    return out


def _ws_benchmark(symbol: str) -> Optional[Dict[str, Any]]:
    closes = _ws_closes([symbol], "2y").get(symbol) or []
    if not closes:
        return None
    acts = extras_mod.corporate_actions(YF_PROVIDER, symbol) or {}
    return {"symbol": symbol, "closes": closes,
            "dividends": [[d.get("date"), d.get("amount")] for d in acts.get("dividends") or [] if d.get("amount")],
            "source": "Yahoo Finance daily closes (split-adjusted) and dividend history"}


def _ws_spot(sym: str) -> Optional[Dict[str, Any]]:
    q = YF_PROVIDER.quote(sym) or {}
    if q.get("price") is None:
        return None
    return {"price": q.get("price"), "as_of": q.get("as_of"), "market_time": q.get("market_time"),
            "source": "Yahoo Finance", "delayed_minutes": q.get("delayed_minutes")}


def _ws_div(sym: str) -> Dict[str, Any]:
    q = YF_PROVIDER.quote(sym) or {}
    ex = _ex_dividend(sym)
    upcoming = ex if ex and ex >= session_mod.market_today().isoformat() else None
    return {"yield": q.get("dividend_yield"), "next_ex_date": upcoming}


def _ws_market_ref() -> Dict[str, Any]:
    spy = YF_PROVIDER.quote("SPY") or {}
    tnx = YF_PROVIDER.quote("^TNX") or {}
    ten = tnx.get("price")
    return {"pe": spy.get("forward_pe") or spy.get("trailing_pe"),
            "pe_basis": "forward" if spy.get("forward_pe") else ("trailing" if spy.get("trailing_pe") else None),
            "ten_year": (ten / 100.0) if ten and ten > 1 else ten, "source": "Yahoo Finance (SPY, ^TNX)"}


def _ws_fundamentals(sym: str) -> Optional[Dict[str, Any]]:
    from .brokerage import scorecard as scorecard_mod
    info = YF_PROVIDER._info(sym) or {}
    return scorecard_mod.fundamentals_from_yahoo(info) if info else None


def _ws_constituents(sym: str) -> Dict[str, Any]:
    from .brokerage import lookthrough as lookthrough_mod
    return lookthrough_mod.constituents(sym)


def _ws_price(sym: str) -> Optional[Dict[str, Any]]:
    q = YF_PROVIDER.quote(sym) or {}
    return {"price": q.get("price"), "as_of": q.get("as_of"), "sector": q.get("sector")} if q.get("price") else None


# The development sandbox prices its demo holdings at the same delayed quotes Home values them at, so the
# broker's total and Home's figure agree (no effect with SnapTrade).
brokerage_service.set_sandbox_prices(_ws_quotes)

brokerage_workspace.set_market(
    sector_of=lambda s: (YF_PROVIDER.profile(s) or {}).get("sector"),
    country_of=lambda s: (YF_PROVIDER.profile(s) or {}).get("country"),
    earnings_calendar_of=_ws_earnings_calendar,
    dividend_of=_ws_dividend,
    quotes_of=_ws_quotes,
    news_of=lambda s: YF_PROVIDER.news(s, limit=12) or [],
    # The name, sector and industry the briefing's relevance test reads: the
    # profile, kept a day, rather than the 30-second quote scrape (the holdings
    # are priced from session quotes, so that would be a fresh request each).
    company_of=lambda s: YF_PROVIDER.profile(s) or {},
    closes_of=_ws_closes,
    benchmark_of=_ws_benchmark,
    spot_of=_ws_spot,
    div_of=_ws_div,
    rate=lambda: rates_mod.risk_free(YF_PROVIDER),
    scenario_market=_scenario_market,
    market_ref=_ws_market_ref,
    fundamentals_of=_ws_fundamentals,
    constituents_of=_ws_constituents,
    price_of=_ws_price,
    desk_served=lambda: desk_edition_mod.served(datetime.now(timezone.utc), session_mod),
    named_in=catalyst_rules_mod.named_companies,
    catalysts_of=lambda s: (catalysts_mod.ticker_catalysts(YF_PROVIDER, s) or {}).get("rows") or [],
)
def _portfolio_spend_guard(request: Request) -> None:
    _spend_guard(request)
    _count_question(request, "portfolio")


brokerage_ws_routes.set_hooks(spend_guard=_portfolio_spend_guard,
                              write_brief=ai.write_portfolio_brief)


@app.on_event("startup")
async def _brokerage_background() -> None:
    """Owed provider deletions, plan lapses and daily syncs. Only when
    brokerage linking is configured; a deployment without it starts nothing."""
    if brokerage_service.status()["enabled"]:
        asyncio.create_task(brokerage_routes.background_loop())


@app.on_event("startup")
async def _migrate_accounts() -> None:
    """Bring the accounts schema up to date on boot.

    On boot rather than as a deploy step because the deploy *is* a git push:
    there is no place to run a command between the build finishing and the
    container serving traffic. The runner is idempotent, so this is a no-op on
    every boot after the first."""
    try:
        applied = await _run(accounts_db.migrate)
        if applied:
            logging.getLogger("optic").info(
                "accounts database: applied migrations %s", applied)
    except Exception as exc:                     # a broken accounts db must not
        # take the whole terminal down: every research endpoint works without it.
        logging.getLogger("optic").error(
            "accounts database unavailable, sign-in will fail: %s", exc)


# --------------------------------------------------------------------- static
#
# Mounted at "/" (not "/static") so index.html's own asset references
# (styles.css, app.js, charts.js) are plain siblings — the same relative
# paths that resolve correctly if someone opens the file directly from disk
# instead of through the server. This mount must stay the last route
# registered: Starlette matches in registration order, and a mount at "/"
# would otherwise shadow every /api/* route above it.

# Two problems this block fixes, both of which present as "my change didn't ship":
#
# 1. Plain StaticFiles sends ETag and Last-Modified but no Cache-Control. With no
#    explicit policy a browser is free to apply heuristic freshness, and Chrome
#    caches index.html for a fraction of its age without revalidating. The
#    ?v= query on the asset tags cannot help: it lives *inside* the HTML that is
#    itself stale, so an old page keeps requesting the old assets and every
#    change looks like it silently did nothing.
#
# 2. The ?v= number in index.html was maintained by hand, so shipping an edit
#    meant remembering to bump it. _ASSET_V derives it from the mtimes of the
#    three assets instead, and the "/" route below substitutes it on the way
#    out. The literal in the file stays as the fallback for opening index.html
#    straight from disk, where there is no server to rewrite anything.


def _asset_version() -> str:
    """A cache key that changes whenever any front-end asset changes.

    The icons are in this list and were not, which is why a recolour did not
    reach anybody: the stamp is the newest mtime across the set, so a change to
    a file outside it moves nothing and every cached copy stays valid. The icon
    went from blue to amber in the repository and Chrome kept drawing blue,
    correctly, because nothing it could see had changed.

    Favicons need this more than the other assets rather than less. Chrome keeps
    them in a separate store with its own lifetime, does not reliably refetch
    them on a normal reload, and the one place the app is seen while nobody is
    looking at it is the bookmarks bar.
    """
    stamp = 0
    for name in ("app.js", "auth.js", "charts.js", "valuation.js", "research.js", "styles.css",
                 "icon.svg", "icon-192.png", "icon-512.png",
                 "apple-touch-icon.png", "site.webmanifest"):
        try:
            stamp = max(stamp, int((STATIC_DIR / name).stat().st_mtime))
        except OSError:
            continue
    return str(stamp)


@app.get("/api/build")
async def build_stamp(request: Request) -> Dict[str, Any]:
    """The front end's current version, for a page left open to compare with
    the one it loaded (see `checkForNewBuild` in app.js). The same stamp the
    asset tags carry, nine file stats and nothing else."""
    out = {"build": _asset_version()}
    v2_dir = STATIC_DIR / "v2"
    if (v2_dir / "index.html").exists():
        # v2 compares its own stamp (app/frontend.py), so a v2-only change does
        # not ask classic tabs to reload, and the reverse
        out["v2"] = frontend.v2_build(v2_dir)
        # and learns of a rollback: what "/" now serves this reader, and
        # whether v2 is open to them at all (OPTIC_V2_ACCESS)
        owner = _is_owner(request)
        out["ui"] = frontend.choose(request.cookies.get(frontend.COOKIE), owner)
        out["v2_open"] = frontend.v2_allowed(owner)
    return out


class _NoCacheHTML(StaticFiles):
    """Revalidate HTML every time; let ETag turn that into a cheap 304.

    Assets get the same treatment rather than a long max-age. A far-future
    max-age would be safe only if the ?v= key were guaranteed correct, and
    trusting that is what broke above. The exception is a v2 asset requested
    at its content-versioned address (frontend.v2_page writes those): that
    address changes whenever the file does, so it is cached as immutable."""

    def file_response(self, *args: Any, **kwargs: Any) -> Any:
        resp = super().file_response(*args, **kwargs)
        scope = kwargs.get("scope") if "scope" in kwargs else (args[2] if len(args) > 2 else {})
        long_cache = frontend.cache_header((scope or {}).get("path", ""), ((scope or {}).get("query_string") or b"").decode("latin-1"))
        resp.headers["Cache-Control"] = long_cache or resp.headers.get("Cache-Control") or "no-cache"
        return resp


def _is_owner(request: Request) -> bool:
    try:
        return bool(auth_admin.is_admin(auth_deps.current_user(request)))
    except Exception:  # an unreadable session is a guest, not an error page
        return False


if STATIC_DIR.exists():
    _INDEX = STATIC_DIR / "index.html"
    _V2_DIR = STATIC_DIR / "v2"

    def _classic_page(request: Optional[Request] = None) -> Response:
        """index.html with the asset version stamped in from the file mtimes,
        marked when v2 is open to this reader so its footer can offer it."""
        html = _INDEX.read_text(encoding="utf-8")
        html = re.sub(r"\?v=\d+", "?v=" + _asset_version(), html)
        if request is not None and (_V2_DIR / "index.html").exists() and frontend.v2_allowed(_is_owner(request)):
            html = html.replace("<html", '<html data-v2-available="1"', 1)
        return Response(content=html, media_type="text/html",
                        headers={"Cache-Control": "no-cache", "Vary": "Cookie"})

    def _v2_page() -> Response:
        return Response(content=frontend.v2_page(_V2_DIR), media_type="text/html",
                        headers={"Cache-Control": "no-cache", "Vary": "Cookie"})

    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> Any:
        """The classic app or v2, by OPTIC_DEFAULT_UI and the reader's optic_ui
        choice (app/frontend.py). Classic unless both say otherwise."""
        if (_V2_DIR / "index.html").exists() and frontend.choose(request.cookies.get(frontend.COOKIE), _is_owner(request)) == "v2":
            return _v2_page()
        return _classic_page(request)

    @app.get("/classic", include_in_schema=False)
    async def classic(request: Request) -> Any:
        """The classic app while OPTIC_CLASSIC is on, whatever "/" serves. Off, v2: an old bookmark or the
        classic app's own links land on the one front end rather than on a page that is switched off."""
        if not frontend.classic_on() and (_V2_DIR / "index.html").exists():
            return _v2_page()
        return _classic_page(request)

    @app.get("/v2/", include_in_schema=False)
    @app.get("/v2/index.html", include_in_schema=False)
    async def v2_index(request: Request) -> Any:
        """v2, unless it is limited to the owner (OPTIC_V2_ACCESS=owner) and this
        is not the owner: then the classic page, with the same hash route."""
        if not (_V2_DIR / "index.html").exists() or not frontend.v2_allowed(_is_owner(request)):
            return _classic_page(request)
        return _v2_page()

    @app.middleware("http")
    async def v2_gate(request: Request, call_next: Any) -> Any:
        """v2 fails closed (app/frontend.py). For a reader v2 is closed to,
        any address under /v2 (any case, any dot-segments) is the classic page
        or a 404, never a v2 file; and every API answer carries
        X-Optic-V2: closed, so a v2 tab left open learns of it at once."""
        path = request.url.path
        # Classic off: its page, reached by its file name, is v2 too (StaticFiles would serve static/index.html)
        if not frontend.classic_on() and request.method in ("GET", "HEAD") and path.lower() in ("/index.html", "/classic/") \
                and (_V2_DIR / "index.html").exists():
            return _v2_page()
        if frontend.v2_path(path):
            if not frontend.v2_allowed(_is_owner(request)):
                if frontend.v2_page_path(path) or path.endswith("/"):
                    return _classic_page(request)
                return Response(status_code=404, headers={"Cache-Control": "no-store", "Vary": "Cookie"})
            resp = await call_next(request)
            resp.headers["Vary"] = "Cookie"
            return resp
        resp = await call_next(request)
        if path.startswith("/api/") and frontend.v2_access() != "all" and not frontend.v2_allowed(_is_owner(request)):
            resp.headers["X-Optic-V2"] = "closed"
        return resp

    app.mount("/", _NoCacheHTML(directory=str(STATIC_DIR), html=True), name="static")


# ------------------------------------------------------- response headers
#
# The pitch audit (2026-10-22) found no CSP, frame protection, HSTS or
# nosniff on the live site: Railway's edge and Cloudflare in front of it add
# none. Added here, outermost (the last middleware registered wraps the rest,
# so v2_gate's early answers carry them too), and deliberately:
#
# - Enforced now, because nothing legitimate needs the opposite: nosniff; no
#   framing anywhere (X-Frame-Options and frame-ancestors, as no page of Optic
#   is embedded and a framed sign-in page is how clickjacking works); no
#   plugins; <base> fixed; a referrer that names the site, not the page.
# - HSTS only on a request that arrived over HTTPS, at six months and without
#   includeSubDomains or preload, which are harder to undo than to add.
# - The full content policy as Report-Only first. Every script, stylesheet and
#   font comes from this origin or cdn.jsdelivr.net, with inline scripts (the
#   import map, the theme boot) and inline styles that a strict policy would
#   block; the browser reports what it would have blocked and blocks nothing,
#   so charts, sources and the brokerage and checkout redirects keep working
#   while it is checked on real pages.
CSP_ENFORCED = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
CSP_REPORT_ONLY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "font-src 'self' https://cdn.jsdelivr.net data:; img-src 'self' data: blob: https:; "
    "connect-src 'self'; frame-src 'none'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
)

PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"


@app.middleware("http")
async def security_headers(request: Request, call_next: Any) -> Any:
    resp = await call_next(request)
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Content-Security-Policy", CSP_ENFORCED)
    h.setdefault("Content-Security-Policy-Report-Only", CSP_REPORT_ONLY)
    # Browser features no page uses, off (SEC-09, Phase 10): fullscreen (the chart) and passkeys keep their defaults.
    # The opener policy keeps a page another site opened from reaching back into this one; popups Optic opens are
    # left as they were.
    h.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").split(",")[0].strip()
    if proto == "https":
        h.setdefault("Strict-Transport-Security", "max-age=15552000")
    # A signed-in reader's answers are theirs: no shared cache may keep one, and an answer for one cookie is never
    # another's. Only /api/auth/me, the admin routes and the streams said so before (Phase 09 cache audit, H3).
    if request.url.path.startswith("/api/"):
        vary = h.get("Vary")
        if not vary or "cookie" not in vary.lower():
            h["Vary"] = (vary + ", Cookie") if vary else "Cookie"
        if auth_config.COOKIE_NAME in request.cookies:
            h.setdefault("Cache-Control", "private, no-store")
    return resp
