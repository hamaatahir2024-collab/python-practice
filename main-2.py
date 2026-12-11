#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FB Credential → Cookie + Token Extractor

بەکارهێنان:
  python fb_extract.py -u user@mail.com -p 'password'
  python fb_extract.py -f accounts.txt --json out.json
  python fb_extract.py --cookie "c_user=1000...; xs=abc..." --token-only
"""

import argparse
import base64
import json
import os
import re
import sys
import time

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ───────────────────────── ڕێکخستن ─────────────────────────

HOST       = "https://mbasic.facebook.com"
LOGIN_PAGE = HOST + "/login/?next&ref=dbl&refid=8"
LOGIN_POST = (HOST + "/login/device-based/regular/login/"
              "?refsrc=https%3A%2F%2Fmbasic.facebook.com%2F&lwv=100&refid=8")
GRAPH      = "https://graph.facebook.com"

TIMEOUT     = 25
MAX_RETRIES = 3

HIDDEN = {"lsd", "jazoest", "m_ts", "li", "try_number",
          "unrecognized_tries", "login", "bi_xrwh", "__a"}

UA = ("Mozilla/5.0 (Linux; Android 10; SM-A205U) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/88.0.4324.181 Mobile Safari/537.36")

HEADERS = {
    "origin": HOST,
    "referer": LOGIN_PAGE,
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9,id;q=0.8",
    "content-type": "application/x-www-form-urlencoded",
    "user-agent": UA,
}

TOKEN_RE = re.compile(r"EAA[A-Za-z0-9]{20,}")

class C:
    G = "\033[92m"; R = "\033[91m"; Y = "\033[93m"; B = "\033[94m"; X = "\033[0m"

NO_COLOR = False

def c_(t, code):
    return t if NO_COLOR else code + t + C.X

# ───────────────────────── سەشن ─────────────────────────

def _retry():
    kw = dict(total=MAX_RETRIES, backoff_factor=0.7,
              status_forcelist=(429, 500, 502, 503, 504),
              raise_on_status=False)
    m = frozenset(["GET", "POST"])
    try:
        return Retry(allowed_methods=m, **kw)
    except TypeError:
        return Retry(method_whitelist=m, **kw)

def new_session(cookies=None):
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=_retry(), pool_maxsize=16))
    s.headers.update(HEADERS)
    if cookies:
        s.cookies.update(cookies)
    return s

# ───────────────────────── لۆگین ─────────────────────────

def hidden_fields(html):
    data = {}
    for inp in BeautifulSoup(html, "html.parser").find_all("input"):
        n = inp.get("name")
        if n in HIDDEN:
            data[n] = inp.get("value", "")
    return data

def login(session, email, password):
    """ok | 2fa | checkpoint | bad | error"""
    try:
        page = session.get(LOGIN_PAGE, timeout=TIMEOUT)
        data = hidden_fields(page.text)
        data.update({
            "email": email, "pass": password,
            "prefill_contact_point": "", "prefill_source": "",
            "prefill_type": "", "first_prefill_source": "",
            "first_prefill_type": "", "had_cp_prefilled": "false",
            "had_password_prefilled": "false",
            "is_smart_lock": "false", "_fb_noscript": "true",
        })
        r = session.post(LOGIN_POST, data=data, timeout=TIMEOUT,
                         allow_redirects=True)
    except requests.RequestException as e:
        print(c_(f"    [!] Network: {e}", C.R))
        return "error"

    cookies = session.cookies.get_dict()
    low = r.text.lower()

    if "c_user" in cookies:
        return "ok"
    if "approvals_code" in r.text or "two-factor" in low or "two_factor" in low:
        return handle_2fa(session, r, email)
    if "checkpoint" in cookies or "/checkpoint/" in r.url:
        return "checkpoint"
    if "someting went wrong" in low or "something went wrong" in low:
        return "error"
    return "bad"

def handle_2fa(session, response, email):
    print(c_("    [*] 2FA داواکرا.", C.Y))
    for step in range(4):
        soup = BeautifulSoup(response.text, "html.parser")
        form = soup.find("form")
        if not form:
            break

        data = {}
        for inp in form.find_all("input"):
            n = inp.get("name")
            if n:
                data[n] = inp.get("value", "")

        action = form.get("action") or response.url
        if action.startswith("/"):
            action = HOST + action

        if "approvals_code" in data or "approvals_code" in response.text:
            code = input(c_("    [*] کۆدی 2FA:> ", C.G)).strip()
            data["approvals_code"] = code

        try:
            response = session.post(action, data=data, timeout=TIMEOUT,
                                    allow_redirects=True)
        except requests.RequestException:
            return "error"

        if "c_user" in session.cookies.get_dict():
            return "ok"

        low = response.text.lower()
        if "approvals_code" not in low and "continue" not in low:
            break

    return "ok" if "c_user" in session.cookies.get_dict() else "checkpoint"

# ───────────────────────── تۆکن ─────────────────────────

def derive_token(c_user, xs):
    """شێوازی fallback: دروستکردنی تۆکن لە کوکییەکان."""
    raw = f"{c_user}|{xs}".encode()
    return "EAAB" + base64.b64encode(raw).decode().rstrip("=")

def verify_token(token):
    try:
        r = requests.get(GRAPH + "/me",
                         params={"fields": "id,name", "access_token": token},
                         timeout=TIMEOUT)
        js = r.json()
        return None if "error" in js else js
    except Exception:
        return None

def scrape_token(session):
    """هەوڵدان بۆ دۆزینەوەی تۆکنی ڕاستەقینە لە وەڵامەکانی فەیسبووک."""
    endpoints = [
        "https://www.facebook.com/",
        "https://business.facebook.com/business_locations",
        "https://www.facebook.com/comet/",
        "https://mbasic.facebook.com/",
    ]
    found = []
    for url in endpoints:
        try:
            r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
        except requests.RequestException:
            continue
        for m in TOKEN_RE.findall(r.text):
            if m not in found:
                found.append(m)
        if found:
            break

    for tok in found:
        info = verify_token(tok)
        if info:
            return tok, info

    c_user = session.cookies.get("c_user")
    xs = session.cookies.get("xs")
    if c_user and xs:
        tok = derive_token(c_user, xs)
        info = verify_token(tok)
        return tok, info          # info ممکن None بێت
    return None, None

# ───────────────────────── پرۆسێس ─────────────────────────

COOKIE_KEYS = ["c_user", "xs", "datr", "sb", "fr", "presence", "locale"]

def cookie_string(session):
    jar = session.cookies.get_dict()
    return "; ".join(f"{k}={jar[k]}" for k in COOKIE_KEYS if k in jar)

def process(email, password, want_token=True, want_cookie=True):
    result = {"email": email, "status": None, "cookies": None,
              "token": None, "uid": None, "name": None}

    session = new_session()
    status = login(session, email, password)
    result["status"] = status

    if status not in ("ok", "checkpoint"):
        print(c_(f"    [!] {email} → {status}", C.R))
        return result

    ck = cookie_string(session)
    result["cookies"] = ck
    result["uid"] = session.cookies.get("c_user")
    print(c_(f"    [+] {email} → کوکی وەرگیرا (status={status})", C.G))

    if want_cookie:
        print(c_("    [cookies] ", C.B) + ck)

    if want_token and status == "ok":
        token, info = scrape_token(session)
        if token:
            result["token"] = token
            if info:
                result["name"] = info.get("name")
                result["uid"] = info.get("id", result["uid"])
            print(c_("    [token]   ", C.B) + token)
            print(c_(f"    [account] {result.get('name')} ({result.get('uid')})", C.G))
        else:
            print(c_("    [!] تۆکن دەرنەهات (لەوانەیە سێشنەکە سنووردار بێت).", C.R))

    return result

def parse_cookie_string(raw):
    out = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out

# ───────────────────────── CLI ─────────────────────────

def main():
    global NO_COLOR
    p = argparse.ArgumentParser(description="FB Credential → Cookie + Token")
    p.add_argument("-u", "--user", help="ئیمەیل / ژمارە")
    p.add_argument("-p", "--password")
    p.add_argument("-f", "--file", help="فایل: email|password بۆ هەر دێرێک")
    p.add_argument("--cookie", help="کوکیی ئامادە بۆ دەربهێنانی تۆکن")
    p.add_argument("--json", dest="json_out")
    p.add_argument("--token-only", action="store_true")
    p.add_argument("--no-color", action="store_true")
    args = p.parse_args()

    NO_COLOR = args.no_color or not sys.stdout.isatty()

    # حاڵەتی کوکی
    if args.cookie:
        session = new_session(parse_cookie_string(args.cookie))
        tok, info = scrape_token(session)
        if args.token_only:
            print(tok or "")
            return
        print(json.dumps({"token": tok, "account": info}, indent=2,
                         ensure_ascii=False))
        return

    jobs = []
    if args.user:
        jobs.append((args.user, args.password or ""))
    elif args.file:
        with open(args.file, encoding="utf-8") as f:
            for line in f:
                if "|" in line:
                    u, pw = line.strip().split("|", 1)
                    jobs.append((u.strip(), pw.strip()))
    else:
        jobs.append((input("Email/ID: ").strip(), input("Password: ").strip()))

    results = []
    for u, pw in jobs:
        if not pw:
            pw = input(f"Password for {u}: ").strip()
        results.append(process(u, pw, want_token=not args.token_only,
                               want_cookie=not args.token_only))
        time.sleep(1)

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(c_(f"\n    [*] Saved: {args.json_out}", C.G))

    ok = sum(1 for r in results if r["token"])
    print(c_(f"\n    [*] {ok}/{len(results)} تۆکنی سەرکەوتوو", C.Y))

if __name__ == "__main__":
    main()