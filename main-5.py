#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
snapreport - automated Snapchat account reporting.

Flow: login (persistent session) -> search target -> open profile -> Report ->
pick reason -> submit -> verify toast -> persist status in SQLite.

Selectors live in SELECTORS and are intentionally multi-candidate: Snapchat's
web DOM changes often. On a selector miss the script saves a screenshot + DOM
dump to artifacts/ and (with --pause-on-miss) pauses so you can fix the flow.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import logging
import os
import random
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("PyYAML is required: pip install pyyaml")

from playwright.sync_api import (
    BrowserContext,
    Locator,
    Page,
    TimeoutError as PWTimeoutError,
    sync_playwright,
)

LOG = logging.getLogger("snapreport")

# --------------------------------------------------------------------------- #
# Selectors (first match wins). Update here when Snapchat changes its DOM.
# --------------------------------------------------------------------------- #
SELECTORS: dict[str, list[str]] = {
    "login_username": [
        'input[name="accountIdentifier"]',
        "#accountIdentifier",
        'input[autocomplete="username"]',
        'input[type="text"]',
    ],
    "login_next": ['button[type="submit"]', "#next", 'button:has-text("Next")'],
    "login_password": ['input[name="password"]', 'input[type="password"]'],
    "login_submit": ['button[type="submit"]', "#submit", 'button:has-text("Log In")'],
    "logged_in": [
        '[data-testid="chat-list"]',
        'input[placeholder*="Search" i]',
        '[data-testid="search-input"]',
    ],
    "interstitial": [
        'button:has-text("Continue")',
        'button:has-text("Got it")',
        'button:has-text("Not now")',
    ],
    "search_input": [
        'input[placeholder*="Search" i]',
        '[data-testid="search-input"]',
        'input[type="search"]',
    ],
    "chat_header": [
        '[data-testid="chat-header"]',
        '[data-testid="chat-header-title"]',
        'header [role="button"]',
    ],
    "more_menu": [
        '[data-testid="more-button"]',
        '[data-testid="profile-more-button"]',
        'button[aria-label*="More" i]',
        'button[aria-label*="option" i]',
    ],
    "menu_report": [
        '[role="menuitem"]:has-text("Report")',
        'button:has-text("Report")',
        'text=Report',
    ],
    "report_dialog": [
        '[role="dialog"]',
        '[data-testid="report-dialog"]',
        '[aria-modal="true"]',
    ],
    "report_submit": [
        '[data-testid="report-submit"]',
        '[role="dialog"] button:has-text("Submit")',
        '[role="dialog"] button:has-text("Send")',
        'button:has-text("Submit")',
    ],
    "report_toast": [
        'text=/thanks for reporting/i',
        'text=/report .*sent/i',
        'text=/received your report/i',
    ],
    "captcha": [
        'iframe[src*="recaptcha"]',
        'iframe[src*="hcaptcha"]',
        '[data-testid="captcha"]',
    ],
    "twofa": [
        'input[name="code"]',
        'input[autocomplete="one-time-code"]',
        'text=/verify|two-factor|verification code/i',
    ],
}

REASON_FALLBACK = "Spam"  # used when a configured reason is not found in the dialog


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
@dataclass
class Settings:
    base_url: str = "https://web.snapchat.com/"
    headless: bool = False
    slow_mo_ms: int = 60
    nav_timeout_ms: int = 45_000
    action_timeout_ms: int = 12_000
    min_delay_s: float = 6.0
    max_delay_s: float = 18.0
    daily_cap_per_account: int = 25
    max_retries: int = 2
    artifacts_dir: str = "artifacts"
    state_dir: str = "state"
    db_path: str = "state/reports.db"


@dataclass
class Account:
    label: str
    username: str
    password: str

    def __post_init__(self) -> None:
        if self.password.startswith("env:"):
            var = self.password[4:]
            self.password = os.environ.get(var, "")
            if not self.password:
                LOG.warning("env var %s is empty for account %s", var, self.label)


@dataclass
class Target:
    username: str
    reasons: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class Config:
    settings: Settings
    accounts: list[Account]
    targets: list[Target]
    reasons: list[str]

    @classmethod
    def load(cls, path: Path) -> "Config":
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        settings = Settings(**{k: v for k, v in raw.items()
                               if k in Settings.__dataclass_fields__})
        reasons = list(raw.get("reasons") or [REASON_FALLBACK])
        accounts = [
            Account(label=a.get("label") or a["username"],
                    username=a["username"],
                    password=str(a.get("password", "")))
            for a in raw.get("accounts", [])
        ]
        targets = [
            Target(username=t["username"],
                   reasons=list(t.get("reasons") or reasons),
                   note=t.get("note", ""))
            for t in raw.get("targets", [])
        ]
        if not accounts:
            raise ValueError("config.yaml: no accounts defined")
        return cls(settings, accounts, targets, reasons)


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #
SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    target      TEXT NOT NULL,
    reason      TEXT NOT NULL,
    account     TEXT NOT NULL,
    status      TEXT NOT NULL,
    detail      TEXT,
    screenshot  TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE(target, reason, account)
);
CREATE INDEX IF NOT EXISTS idx_attempts_status ON attempts(status);
CREATE INDEX IF NOT EXISTS idx_attempts_created ON attempts(created_at);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def upsert(self, target: str, reason: str, account: str, status: str,
               detail: str = "", screenshot: Optional[str] = None) -> None:
        ts = now_iso()
        self.conn.execute(
            """INSERT INTO attempts(target, reason, account, status, detail,
                                    screenshot, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(target, reason, account) DO UPDATE SET
                 status=excluded.status,
                 detail=excluded.detail,
                 screenshot=COALESCE(excluded.screenshot, attempts.screenshot),
                 updated_at=excluded.updated_at""",
            (target, reason, account, status, detail, screenshot, ts, ts),
        )
        self.conn.commit()

    def done(self, target: str, reason: str, account: str) -> Optional[str]:
        row = self.conn.execute(
            "SELECT status FROM attempts WHERE target=? AND reason=? AND account=?",
            (target, reason, account),
        ).fetchone()
        return row["status"] if row else None

    def count_today(self, account: str) -> int:
        day = datetime.now().strftime("%Y-%m-%d")
        return self.conn.execute(
            "SELECT COUNT(*) c FROM attempts WHERE account=? AND status IN ('sent','verified') "
            "AND substr(updated_at,1,10)=?",
            (account, day),
        ).fetchone()["c"]

    def rows(self, statuses: Optional[list[str]] = None) -> list[sqlite3.Row]:
        q = "SELECT * FROM attempts"
        args: list[Any] = []
        if statuses:
            q += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args = statuses
        q += " ORDER BY updated_at DESC"
        return self.conn.execute(q, args).fetchall()

    def close(self) -> None:
        self.conn.close()


# --------------------------------------------------------------------------- #
# Browser session
# --------------------------------------------------------------------------- #
class SnapSession:
    """One logged-in browser context bound to one account (persistent profile)."""

    def __init__(self, cfg: Config, account: Account, debug: bool,
                 pause_on_miss: bool, dry_run: bool) -> None:
        self.cfg = cfg
        self.s = cfg.settings
        self.account = account
        self.debug = debug
        self.pause_on_miss = pause_on_miss
        self.dry_run = dry_run
        self.profile_dir = Path(self.s.state_dir) / "profiles" / account.label
        self.page: Optional[Page] = None

    # -- lifecycle ---------------------------------------------------------
    @contextlib.contextmanager
    def open(self) -> Iterator["SnapSession"]:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        Path(self.s.artifacts_dir).mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=self.s.headless,
                slow_mo=self.s.slow_mo_ms,
                args=["--disable-blink-features=AutomationControlled"],
                viewport={"width": 1440, "height": 900},
            )
            try:
                self.page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self.page.set_default_timeout(self.s.action_timeout_ms)
                self.page.set_default_navigation_timeout(self.s.nav_timeout_ms)
                yield self
            finally:
                with contextlib.suppress(Exception):
                    ctx.close()

    # -- primitives --------------------------------------------------------
    def _first(self, key: str, timeout: Optional[int] = None) -> Optional[Locator]:
        timeout = timeout or self.s.action_timeout_ms
        per = max(500, timeout // max(1, len(SELECTORS[key])))
        for sel in SELECTORS[key]:
            loc = self.page.locator(sel).first
            try:
                loc.wait_for(state="visible", timeout=per)
                return loc
            except PWTimeoutError:
                continue
        return None

    def _need(self, key: str, timeout: Optional[int] = None) -> Locator:
        loc = self._first(key, timeout)
        if loc is None:
            self.on_miss(f"selector '{key}' not found")
            raise RuntimeError(f"selector group '{key}' failed")
        return loc

    def click(self, key: str, timeout: Optional[int] = None) -> None:
        self._need(key, timeout).click()
        self.pause(0.6, 1.6)

    def fill(self, key: str, text: str) -> Locator:
        loc = self._need(key)
        loc.click()
        loc.fill("")
        loc.type(text, delay=random.randint(40, 110))
        return loc

    def pause(self, lo: Optional[float] = None, hi: Optional[float] = None) -> None:
        time.sleep(random.uniform(lo if lo is not None else self.s.min_delay_s,
                                  hi if hi is not None else self.s.max_delay_s))

    def on_miss(self, msg: str) -> None:
        LOG.error(msg)
        self.snapshot(msg.replace(" ", "_")[:40])
        if self.pause_on_miss and not self.s.headless:
            input("  >> fix it in the browser, then press Enter to continue...")

    def snapshot(self, tag: str) -> Optional[str]:
        if not self.page:
            return None
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = Path(self.s.artifacts_dir) / f"{stamp}-{tag}"
        try:
            self.page.screenshot(path=f"{base}.png", full_page=True)
            Path(f"{base}.html").write_text(self.page.content(), encoding="utf-8")
            LOG.info("artifact saved: %s.png", base)
            return f"{base}.png"
        except Exception as exc:  # noqa: BLE001
            LOG.debug("snapshot failed: %s", exc)
            return None

    # -- auth --------------------------------------------------------------
    def ensure_login(self) -> None:
        self.page.goto(self.cfg.settings.base_url, wait_until="domcontentloaded")
        self.pause(2, 4)
        if self._first("logged_in", timeout=6000):
            LOG.info("[%s] session reused", self.account.label)
            return
        LOG.info("[%s] logging in as %s", self.account.label, self.account.username)
        if not self.account.password:
            self.on_miss("password missing")
            raise RuntimeError("no password")

        self.fill("login_username", self.account.username)
        if not self._first("login_password", timeout=2500):
            with contextlib.suppress(RuntimeError):
                self.click("login_next", timeout=6000)
        self.fill("login_password", self.account.password)
        self.click("login_submit")

        # 2FA / captcha / interstitials
        for _ in range(3):
            self.pause(3, 6)
            if self._first("logged_in", timeout=4000):
                break
            if self._first("captcha", timeout=1500) or self._first("twofa", timeout=1500):
                if self.s.headless:
                    LOG.warning("2FA/captcha needs a headed browser (set headless: false)")
                print(f"  >> [{self.account.label}] 2FA/captcha: complete it in the browser, then press Enter")
                input()
            inter = self._first("interstitial", timeout=1200)
            if inter:
                with contextlib.suppress(Exception):
                    inter.click()
        if not self._first("logged_in", timeout=20_000):
            self.on_miss("login failed")
            raise RuntimeError("login failed")
        LOG.info("[%s] logged in", self.account.label)

    # -- reporting ---------------------------------------------------------
    def open_target(self, username: str) -> None:
        box = self.fill("search_input", username)
        self.pause(1.2, 2.2)
        handle = username.lstrip("@")
        row = self.page.locator(
            f'[role="listitem"]:has-text("{handle}"), '
            f'[data-testid="search-result"]:has-text("{handle}")'
        ).first
        try:
            if row.count() and row.is_visible():
                row.click()
            else:
                box.press("Enter")
        except Exception:  # noqa: BLE001
            box.press("Enter")
        self.pause(2.5, 4.5)
        self.click("chat_header", timeout=15_000)
        self.pause(1.5, 3)

    def choose_reason(self, reason: str) -> str:
        dialog = self.page.locator('[role="dialog"], [aria-modal="true"]').first
        for candidate in (reason, REASON_FALLBACK):
            loc = dialog.locator(f'text="{candidate}"').first
            if not loc.count():
                loc = dialog.locator(f'text=/{re.escape(candidate)}/i').first
            if loc.count():
                with contextlib.suppress(Exception):
                    loc.click()
                    self.pause(0.5, 1.2)
                    return candidate
        # last resort: first radio-ish option
        opt = dialog.locator('[role="radio"], input[type="radio"], li').first
        with contextlib.suppress(Exception):
            opt.click()
            self.pause(0.5, 1)
        return "default"

    def report_once(self, reason: str) -> tuple[str, str]:
        """Returns (status, detail)."""
        self.click("more_menu")
        self.click("menu_report")
        self._need("report_dialog")
        used = self.choose_reason(reason)
        detail = "" if used == reason else f"reason '{reason}' -> '{used}'"
        if self.dry_run:
            self.snapshot(f"dryrun-{reason}")
            self.page.keyboard.press("Escape")
            return "dry_run", detail or "not submitted"
        self.click("report_submit")
        toast = self._first("report_toast", timeout=8000)
        self.page.keyboard.press("Escape")
        self.pause(0.8, 1.6)
        if toast:
            return "verified", detail or "toast confirmed"
        return "sent", detail or "submitted, toast not seen"


# --------------------------------------------------------------------------- #
# Runner
# --------------------------------------------------------------------------- #
class Runner:
    def __init__(self, cfg: Config, store: Store, args: argparse.Namespace) -> None:
        self.cfg = cfg
        self.store = store
        self.args = args
        self.failures = 0

    def _accounts(self) -> list[Account]:
        if not self.args.accounts:
            return self.cfg.accounts
        wanted = set(self.args.accounts)
        return [a for a in self.cfg.accounts if a.label in wanted]

    def _targets(self) -> list[Target]:
        if self.args.target:
            return [Target(username=self.args.target,
                           reasons=self.args.reasons or self.cfg.reasons)]
        return self.cfg.targets

    def run(self) -> int:
        for account in self._accounts():
            if self.args.login_only:
                with SnapSession(self.cfg, account, self.args.debug,
                                 self.args.pause_on_miss, True).open() as s:
                    s.ensure_login()
                continue

            sent_today = self.store.count_today(account.label)
            budget = max(0, self.cfg.settings.daily_cap_per_account - sent_today)
            if budget == 0:
                LOG.warning("[%s] daily cap reached (%s)", account.label, sent_today)
                continue

            with SnapSession(self.cfg, account, self.args.debug,
                             self.args.pause_on_miss, self.args.dry_run).open() as s:
                s.ensure_login()
                for target in self._targets():
                    if budget <= 0:
                        LOG.warning("[%s] budget exhausted, moving on", account.label)
                        break
                    if not self._process_target(s, account, target):
                        budget -= 1

    def _process_target(self, s: SnapSession, account: Account, target: Target) -> bool:
        pending = [
            r for r in target.reasons
            if self.args.force
            or self.store.done(target.username, r, account.label) not in ("sent", "verified")
        ]
        if not pending:
            LOG.info("skip %s on %s (already reported)", target.username, account.label)
            return False

        LOG.info("[%s] target @%s -> %s", account.label, target.username, pending)
        try:
            s.open_target(target.username)
        except Exception as exc:  # noqa: BLE001
            for reason in pending:
                self.store.upsert(target.username, reason, account.label,
                                  "failed", f"open target: {exc}")
            self.failures += 1
            return False

        for reason in pending:
            self.store.upsert(target.username, reason, account.label, "queued", "in progress")
            status, detail = "failed", ""
            for attempt in range(1, self.cfg.settings.max_retries + 2):
                try:
                    status, detail = s.report_once(reason)
                    if status in ("sent", "verified", "dry_run"):
                        break
                except Exception as exc:  # noqa: BLE001
                    detail = f"attempt {attempt}: {exc}"
                    LOG.warning("[%s] @%s / %s -> %s", account.label,
                                target.username, reason, detail)
                    shot = s.snapshot(f"fail-{target.username}-{reason}")
                    self.store.upsert(target.username, reason, account.label,
                                      "failed", detail, shot)
                    s.pause()
                    with contextlib.suppress(Exception):
                        s.page.keyboard.press("Escape")
                    with contextlib.suppress(Exception):
                        s.open_target(target.username)
            else:
                status = "failed"
            if status in ("sent", "verified", "dry_run"):
                self.store.upsert(target.username, reason, account.label, status, detail)
                LOG.info("[%s] @%s / %s -> %s", account.label, target.username, reason, status)
            else:
                self.failures += 1
            s.pause()
        return True


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="snapreport",
                                description="Automated Snapchat account reporting")
    p.add_argument("-c", "--config", default="config.yaml")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--debug", action="store_true", help="screenshot + DOM on every miss")
    p.add_argument("--pause-on-miss", action="store_true", help="pause when a selector fails")
    p.add_argument("--headed", action="store_true", help="force a visible browser")

    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--accounts", nargs="*", help="account labels (default: all)")
        sp.add_argument("--dry-run", action="store_true", help="fill but do not submit")
        sp.add_argument("--force", action="store_true", help="re-report finished pairs")

    login = sub.add_parser("login", help="log in and cache the session")
    common(login)
    login.add_argument("--login-only", action="store_true", default=True)

    rep = sub.add_parser("report", help="report one target")
    common(rep)
    rep.add_argument("--target", required=True)
    rep.add_argument("--reasons", nargs="*")

    run = sub.add_parser("run", help="report every configured target")
    common(run)

    st = sub.add_parser("status", help="show report status")
    st.add_argument("--only", nargs="*", choices=["queued", "sent", "verified",
                                                  "failed", "dry_run"])

    rt = sub.add_parser("retry", help="retry failed attempts")
    common(rt)

    ex = sub.add_parser("export", help="export status to CSV")
    ex.add_argument("--out", default="reports.csv")

    return p


def render_status(rows: list[sqlite3.Row]) -> None:
    if not rows:
        print("no records")
        return
    print(f"{'TARGET':<22}{'REASON':<18}{'ACCOUNT':<12}{'STATUS':<10}{'UPDATED':<21}DETAIL")
    print("-" * 100)
    for r in rows:
        print(f"{r['target'][:21]:<22}{r['reason'][:17]:<18}{r['account'][:11]:<12}"
              f"{r['status']:<10}{r['updated_at'][:19]:<21}{(r['detail'] or '')[:40]}")
    total = len(rows)
    ok = sum(1 for r in rows if r["status"] in ("sent", "verified"))
    print("-" * 100)
    print(f"{total} record(s), {ok} successfully reported")


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    if not Path(args.config).exists():
        sys.exit(f"config not found: {args.config}")

    cfg = Config.load(Path(args.config))
    if args.headed:
        cfg.settings.headless = False
    if args.debug:
        Path(cfg.settings.artifacts_dir).mkdir(parents=True, exist_ok=True)
        logging.getLogger().setLevel(logging.DEBUG)

    store = Store(cfg.settings.db_path)
    try:
        if args.cmd == "status":
            render_status(store.rows(args.only))
            return 0
        if args.cmd == "export":
            rows = store.rows()
            with open(args.out, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["target", "reason", "account", "status", "detail",
                            "updated_at"])
                w.writerows([tuple(r)[1:] for r in rows])
            print(f"exported {len(rows)} rows -> {args.out}")
            return 0
        if args.cmd == "retry":
            args.force = False
            for r in store.rows(["failed"]):
                if not store.done(r["target"], r["reason"], r["account"]) == "failed":
                    continue
                store.upsert(r["target"], r["reason"], r["account"], "queued", "retry")
            runner = Runner(cfg, store, args)
            return 1 if runner.run() and runner.failures else 0

        if args.cmd == "login":
            args.login_only = True
            args.dry_run = True
        elif args.cmd == "run":
            if not cfg.targets:
                sys.exit("no targets in config")
        elif args.cmd == "report":
            args.reasons = args.reasons or cfg.reasons

        runner = Runner(cfg, store, args)
        runner.run()
        return 0 if runner.failures == 0 else 1
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())