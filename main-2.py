#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
 ███████╗ ██████╗    ██████╗ ██╗  ██╗ ███████╗  ██████╗ ██╗  ██╗
 ██╔════╝ ██╔══██╗  ██╔════╝ ██║  ██║ ██╔════╝ ██╔════╝ ██║ ██╔╝
 █████╗   ██████╔╝  ██║      ███████║ █████╗   ██║      █████╔╝
 ██╔══╝   ██╔══██╗  ██║      ██╔══██║ ██╔══╝   ██║      ██╔═██╗
 ██║      ██████╔╝  ╚██████╗ ██║  ██║ ███████╗ ╚██████╗ ██║  ██╗
 ╚═╝      ╚═════╝    ╚═════╝ ╚═╝  ╚═╝ ╚══════╝  ╚═════╝ ╚═╝  ╚═╝

 FB CHECK v2.1 — Yahoo liveness + Facebook existence (httpx)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import string
import sys
import time

import httpx

VERSION = "2.1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

YAHOO_DOMAINS = ["yahoo.com", "ymail.com", "rocketmail.com"]
FIRST = ["james", "emma", "liam", "olivia", "noah", "ava", "lucas", "mia",
         "ahmed", "ali", "dilan", "hama", "zana", "roj", "narin", "sherko"]
LAST = ["smith", "jones", "brown", "khan", "ahmed", "hassan", "karim", "aziz"]

LOGO = [
    "███████╗ ██████╗    ██████╗ ██╗  ██╗ ███████╗  ██████╗ ██╗  ██╗",
    "██╔════╝ ██╔══██╗  ██╔════╝ ██║  ██║ ██╔════╝ ██╔════╝ ██║ ██╔╝",
    "█████╗   ██████╔╝  ██║      ███████║ █████╗   ██║      █████╔╝ ",
    "██╔══╝   ██╔══██╗  ██║      ██╔══██║ ██╔══╝   ██║      ██╔═██╗ ",
    "██║      ██████╔╝  ╚██████╗ ██║  ██║ ███████╗ ╚██████╗ ██║  ██╗",
    "╚═╝      ╚═════╝    ╚═════╝ ╚═╝  ╚═╝ ╚══════╝  ╚═════╝ ╚═╝  ╚═╝",
]

C = {"c": "\033[96m", "m": "\033[95m", "g": "\033[92m",
     "y": "\033[93m", "r": "\033[91m", "d": "\033[90m", "x": "\033[0m"}

STATS = {"checked": 0, "dead": 0, "live": 0, "hit": 0, "error": 0, "_last": 0}
LOCK: asyncio.Lock
POOL: list[httpx.AsyncClient] = []


def banner(conc: int, total: int, npool: int):
    pal = [C["c"], C["c"], C["c"], C["m"], C["m"], C["c"]]
    print()
    for line, col in zip(LOGO, pal):
        print(f"  {col}{line}{C['x']}")
    print(f"  {C['d']}──────────────────────────────────────────────────────────{C['x']}")
    print(f"  {C['y']}Yahoo liveness{C['x']} {C['d']}·{C['x']} "
          f"{C['y']}Facebook existence{C['x']}   {C['d']}v{VERSION} · httpx{C['x']}")
    print(f"  {C['d']}concurrency {C['x']}{C['g']}{conc}{C['x']}"
          f"  {C['d']}·{C['x']}  {C['g']}{total}{C['x']} targets"
          f"  {C['d']}·{C['x']}  {C['g']}{npool}{C['x']} pool\n")


def pick_client() -> httpx.AsyncClient:
    return random.choice(POOL)


def gen_email() -> str:
    base = random.choice(FIRST)
    if random.random() < 0.5:
        base += random.choice(LAST)
    base += "".join(random.choices(string.digits, k=random.randint(2, 4)))
    if random.random() < 0.3:
        base += random.choice([".", "_"]) + random.choice(LAST)
    return f"{base.lower()}@{random.choice(YAHOO_DOMAINS)}"


async def yahoo_check(email: str, cfg) -> str:
    """EXISTS | FREE | UNKNOWN"""
    url = "https://login.yahoo.com/account/module/create?validateField=userId"
    data = {"userId": email, "specId": "yidReg", "validateField": "userId"}
    for i in range(cfg.retries + 1):
        try:
            r = await pick_client().post(url, data=data)
            t = r.text
            if "IDENTIFIER_EXISTS" in t or "IDENTIFIER_TAKEN" in t:
                return "EXISTS"
            if "IDENTIFIER_INVALID" in t or '"valid":true' in t.replace(" ", ""):
                return "FREE"
            return "UNKNOWN"
        except (httpx.HTTPError, asyncio.TimeoutError):
            if i == cfg.retries:
                return "UNKNOWN"
    return "UNKNOWN"


async def fb_check(email: str, cfg):
    """(FOUND|NOTFOUND|UNKNOWN, name)"""
    url = "https://www.facebook.com/ajax/login/help/identify.php?ctx=recover"
    data = {"email": email, "did": "0", "ctx": "recover"}
    hdr = {"X-Requested-With": "XMLHttpRequest",
           "Referer": "https://www.facebook.com/login/identify/?ctx=recover"}
    for i in range(cfg.retries + 1):
        try:
            r = await pick_client().post(url, data=data, headers=hdr)
            body = r.text.replace("for (;;);", "")
            compact = body.replace(" ", "")
            if '"status":"OK"' in compact:
                try:
                    name = json.loads(body).get("name") or ""
                except Exception:
                    name = ""
                return "FOUND", name
            if '"error"' in compact:
                return "NOTFOUND", ""
            return "UNKNOWN", ""
        except (httpx.HTTPError, asyncio.TimeoutError):
            if i == cfg.retries:
                return "UNKNOWN", ""
    return "UNKNOWN", ""


async def handle(raw: str, cfg, out, sem):
    raw = raw.strip()
    if not raw or raw.startswith("#") or "@" not in raw:
        return
    email, _, pw = raw.partition(":") if ":" in raw else (raw, "", "")
    email = email.strip().lower()
    if "@" not in email:
        return

    async with sem:
        async with LOCK:
            STATS["checked"] += 1

        if cfg.parallel:
            y, (st, name) = await asyncio.gather(
                yahoo_check(email, cfg), fb_check(email, cfg))
        else:
            y = await yahoo_check(email, cfg)
            if y == "FREE":
                async with LOCK:
                    STATS["dead"] += 1
                    out["dead"].write(email + "\n")
                return
            if y == "UNKNOWN":
                async with LOCK:
                    STATS["error"] += 1
                return
            st, name = await fb_check(email, cfg)

        line = f"{email}:{pw}" if pw else email
        async with LOCK:
            if y == "FREE":
                STATS["dead"] += 1
                out["dead"].write(email + "\n")
            elif st == "FOUND":
                STATS["hit"] += 1
                out["hit"].write(f"{line} | FB:{name}\n")
                sys.stdout.write(f"\r{C['g']}[HIT]{C['x']} {line} "
                                 f"{C['d']}| FB:{name}{C['x']}\n")
            elif st == "NOTFOUND":
                STATS["live"] += 1
                out["live"].write(line + "\n")
                sys.stdout.write(f"\r{C['c']}[LIVE]{C['x']} {line}\n")
            else:
                STATS["error"] += 1

        if cfg.delay:
            await asyncio.sleep(random.uniform(*cfg.delay))


async def progress(stop: asyncio.Event):
    while not stop.is_set():
        await asyncio.sleep(1)
        rate = STATS["checked"] - STATS["_last"]
        STATS["_last"] = STATS["checked"]
        sys.stdout.write(
            f"\r{C['d']}[{STATS['checked']:>6}]{C['x']} {C['g']}{rate}/s{C['x']}"
            f"   hit {C['g']}{STATS['hit']}{C['x']}"
            f"  live {C['c']}{STATS['live']}{C['x']}"
            f"  dead {C['d']}{STATS['dead']}{C['x']}"
            f"  err {C['r']}{STATS['error']}{C['x']}    ")
        sys.stdout.flush()


def make_client(proxy: str | None, cfg) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        proxy=proxy,
        http2=not cfg.http1,
        trust_env=False,
        follow_redirects=True,
        timeout=httpx.Timeout(cfg.timeout, connect=cfg.timeout),
        limits=httpx.Limits(max_connections=None, max_keepalive_connections=None),
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                 "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"},
    )


async def run(args):
    global LOCK
    LOCK = asyncio.Lock()

    targets = []
    if args.combo:
        with open(args.combo, encoding="utf-8", errors="ignore") as f:
            targets += [l.strip() for l in f if l.strip()]
    targets += [gen_email() for _ in range(args.generate)]
    if not targets:
        sys.exit("هیچ ئامانجێک نییە — -c یان -g بدە")

    # یەک کلاینت بۆ هەر پرۆکسی (پوولی کۆنێکشن جیاواز)
    proxies = args.proxies or [None]
    POOL.extend(make_client(p, args) for p in proxies)

    if not args.no_logo:
        banner(args.concurrency, len(targets), len(POOL))

    out = {
        "hit": open(os.path.join(args.outdir, "hits_fb.txt"), "a", encoding="utf-8"),
        "live": open(os.path.join(args.outdir, "live_emails.txt"), "a", encoding="utf-8"),
        "dead": open(os.path.join(args.outdir, "dead_emails.txt"), "a", encoding="utf-8"),
    }

    # گەرمکردن: کوکی + TLS/HTTP2 بۆ هەردوو سایت
    await asyncio.gather(*(
        c.get("https://login.yahoo.com/") for c in POOL[:20]), return_exceptions=True)
    await asyncio.gather(*(
        c.get("https://www.facebook.com/login/identify/?ctx=recover")
        for c in POOL[:20]), return_exceptions=True)

    sem = asyncio.Semaphore(args.concurrency)
    stop = asyncio.Event()
    prog = asyncio.create_task(progress(stop))
    t0 = time.perf_counter()
    try:
        await asyncio.gather(*(handle(t, args, out, sem) for t in targets))
    finally:
        stop.set()
        await prog
        for c in POOL:
            await c.aclose()
        for f in out.values():
            f.close()

    el = time.perf_counter() - t0
    print(f"\n\n  {C['d']}──────────────────────────────────────────────────────{C['x']}")
    print(f"  {C['y']}FB CHECK{C['x']} — {STATS['checked']} لە {el:.1f}s "
          f"({STATS['checked'] / max(el, .001):.0f}/s)")
    print(f"  {C['g']}HIT {STATS['hit']}{C['x']} · "
          f"{C['c']}LIVE {STATS['live']}{C['x']} · "
          f"DEAD {STATS['dead']} · ERR {STATS['error']}\n")


def main():
    ap = argparse.ArgumentParser(prog="fb_check", description="FB CHECK — Yahoo + Facebook")
    ap.add_argument("-c", "--combo", help="فایلی کۆمبۆ (email یا email:pass)")
    ap.add_argument("-g", "--generate", type=int, default=0, help="چەند ئیمەیل گێنەرەیت بکرێت")
    ap.add_argument("--concurrency", type=int, default=100)
    ap.add_argument("-p", "--proxy-file")
    ap.add_argument("--parallel", action="store_true", help="Yahoo و FB پێکەوە")
    ap.add_argument("--delay", nargs=2, type=float, metavar=("MIN", "MAX"))
    ap.add_argument("--timeout", type=float, default=10)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("-o", "--outdir", default=".")
    ap.add_argument("--no-logo", action="store_true")
    ap.add_argument("--http1", action="store_true", help="HTTP/2 ناچالاک بکە")
    args = ap.parse_args()

    if args.proxy_file:
        with open(args.proxy_file, encoding="utf-8") as f:
            args.proxies = [l.strip() for l in f if l.strip()]
    else:
        args.proxies = []

    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print(f"\n{C['y']}[!] وەستێنرا{C['x']}")


if __name__ == "__main__":
    main()