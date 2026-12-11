#!/usr/bin/env python3
"""
HAMA CASTRO · Stripe Card Checker
Pure terminal build: no HTML, no templates, no web server.
Mobile-friendly: responsive logo and table.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

import stripe
from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.prompt import Confirm, IntPrompt, Prompt
from rich.table import Table
from rich.text import Text

try:  # stripe >= 8 keeps the old alias, newer builds moved it
    from stripe import error as serr
except ImportError:  # pragma: no cover
    from stripe import _error as serr

stripe.max_network_retries = 1
console = Console()

WIDE = 92  # minimum width for the full table

# --------------------------------------------------------------------------
# Branding
# --------------------------------------------------------------------------
LOGO = [
    "█   █  ███  █   █  ███    ████  ███  ████ █████ ████   ███ ",
    "█   █ █   █ ██ ██ █   █  █     █   █ █      █   █   █ █   █",
    "█████ █████ █ █ █ █████  █     █████  ███    █  ████  █   █",
    "█   █ █   █ █   █ █   █  █     █   █     █    █  █  █  █   █",
    "█   █ █   █ █   █ █   █   ████ █   █ ████    █  █   █  ███ ",
]
LOGO_COLORS = ["#c4b5fd", "#a78bfa", "#8b5cf6", "#7c3aed", "#6d28d9"]

COMPACT_LOGO = [
    "▛▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▜",
    "▌ H A M A   C A S T R O",
    "▌ stripe card checker",
    "▙▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▟",
]


def render_logo() -> Text:
    art = Text()
    if console.width >= 64:
        for line, color in zip(LOGO, LOGO_COLORS):
            art.append(line + "\n", style=f"bold {color}")
    else:
        for i, line in enumerate(COMPACT_LOGO):
            color = LOGO_COLORS[min(i + 1, len(LOGO_COLORS) - 1)]
            art.append(line + "\n", style=f"bold {color}")
    return art


# --------------------------------------------------------------------------
# BIN database — add your own: prefix -> meta
# --------------------------------------------------------------------------
BIN_DB: dict[str, dict] = {
    "414720": {"brand": "visa", "type": "credit", "bank": "Chase", "country": "US", "level": "SIGNATURE", "length": 16, "cvv": 3},
    "426684": {"brand": "visa", "type": "credit", "bank": "Bank of America", "country": "US", "level": "CLASSIC", "length": 16, "cvv": 3},
    "435605": {"brand": "visa", "type": "debit", "bank": "Wells Fargo", "country": "US", "level": "CLASSIC", "length": 16, "cvv": 3},
    "476173": {"brand": "visa", "type": "credit", "bank": "Capital One", "country": "US", "level": "PLATINUM", "length": 16, "cvv": 3},
    "519123": {"brand": "mastercard", "type": "credit", "bank": "Citi", "country": "US", "level": "STANDARD", "length": 16, "cvv": 3},
    "542523": {"brand": "mastercard", "type": "credit", "bank": "HSBC", "country": "GB", "level": "STANDARD", "length": 16, "cvv": 3},
    "222300": {"brand": "mastercard", "type": "credit", "bank": "Barclays", "country": "GB", "level": "WORLD", "length": 16, "cvv": 3},
    "378282": {"brand": "amex", "type": "credit", "bank": "American Express", "country": "US", "level": "GOLD", "length": 15, "cvv": 4},
    "371449": {"brand": "amex", "type": "credit", "bank": "American Express", "country": "US", "level": "PLATINUM", "length": 15, "cvv": 4},
    "601111": {"brand": "discover", "type": "credit", "bank": "Discover", "country": "US", "level": "STANDARD", "length": 16, "cvv": 3},
    "353011": {"brand": "jcb", "type": "credit", "bank": "JCB", "country": "JP", "level": "STANDARD", "length": 16, "cvv": 3},
    "305693": {"brand": "diners", "type": "credit", "bank": "Diners Club", "country": "US", "level": "STANDARD", "length": 14, "cvv": 3},
}

DEFAULT_LENGTH = {"amex": 15, "diners": 14}
DEFAULT_CVV = {"amex": 4}

# --------------------------------------------------------------------------
# Luhn
# --------------------------------------------------------------------------
def luhn_checksum(number: str) -> int:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10


def luhn_valid(number: str) -> bool:
    return number.isdigit() and len(number) >= 12 and luhn_checksum(number) == 0


def luhn_complete(partial: str) -> str:
    return partial + str((10 - luhn_checksum(partial + "0")) % 10)


# --------------------------------------------------------------------------
# Brand / BIN helpers
# --------------------------------------------------------------------------
def infer_brand(number: str) -> str:
    if number.startswith("4"):
        return "visa"
    if len(number) >= 4 and 2221 <= int(number[:4]) <= 2720:
        return "mastercard"
    if len(number) >= 2:
        two = number[:2]
        if 51 <= int(two) <= 55:
            return "mastercard"
        if two in ("34", "37"):
            return "amex"
        if two == "65":
            return "discover"
        if two == "35":
            return "jcb"
        if two in ("30", "36", "38"):
            return "diners"
    if number.startswith("6011"):
        return "discover"
    if len(number) >= 3 and 644 <= int(number[:3]) <= 649:
        return "discover"
    return "unknown"


def bin_lookup(number: str) -> dict | None:
    for size in (8, 6, 4):
        if len(number) >= size and number[:size] in BIN_DB:
            return BIN_DB[number[:size]]
    return None


def spaced(number: str) -> str:
    return " ".join(number[i:i + 4] for i in range(0, len(number), 4))


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------
def random_expiry() -> tuple[int, int]:
    today = date.today()
    shift = random.randint(1, 48)
    m = today.month - 1 + shift
    return m % 12 + 1, today.year + m // 12


def parse_fixed_expiry(raw: str | None) -> tuple[int, int] | None:
    if not raw:
        return None
    m = re.fullmatch(r"\s*(\d{1,2})\s*[/\-]\s*(\d{2,4})\s*", raw)
    if not m:
        return None
    month, year = int(m.group(1)), int(m.group(2))
    if year < 100:
        year += 2000
    if not 1 <= month <= 12:
        return None
    return month, year


def generate_cards(bin_prefix: str, count: int,
                   expiry_mode: str = "random",
                   fixed_expiry: str | None = None) -> list[dict]:
    prefix = re.sub(r"\D", "", bin_prefix)
    if len(prefix) < 4:
        raise ValueError("BIN دەبێت لانیکەم 4 ژمارە بێت")

    meta = bin_lookup(prefix)
    brand = meta["brand"] if meta else infer_brand(prefix)
    length = (meta or {}).get("length") or DEFAULT_LENGTH.get(brand, 16)
    cvv_len = (meta or {}).get("cvv") or DEFAULT_CVV.get(brand, 3)
    if length <= len(prefix):
        raise ValueError(f"BIN زۆر درێژە بۆ کارتی {length} ژمارەیی")

    fixed = parse_fixed_expiry(fixed_expiry)
    cards = []
    for _ in range(count):
        body = prefix + "".join(random.choice("0123456789")
                                for _ in range(length - len(prefix) - 1))
        month, year = fixed if (expiry_mode == "fixed" and fixed) else random_expiry()
        cards.append({
            "number": luhn_complete(body),
            "exp_month": month,
            "exp_year": year,
            "cvc": "".join(random.choice("0123456789") for _ in range(cvv_len)),
        })
    return cards


def parse_combos(raw: str) -> list[dict]:
    cards = []
    for line in raw.splitlines():
        parts = [p for p in re.split(r"[|/:,;\s]+", line.strip()) if p]
        if not parts or not parts[0].isdigit():
            continue
        number = parts[0]
        month = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 12
        year = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else date.today().year + 2
        if year < 100:
            year += 2000
        cards.append({
            "number": number, "exp_month": month, "exp_year": year,
            "cvc": parts[3] if len(parts) > 3 else "123",
        })
    return cards


# --------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------
CARD_ERROR_STATUS = {
    "incorrect_number": "INVALID", "invalid_number": "INVALID",
    "invalid_expiry_month": "EXPIRED", "invalid_expiry_year": "EXPIRED",
    "expired_card": "EXPIRED", "incorrect_cvc": "CCV_MISMATCH",
    "incorrect_zip": "CCV_MISMATCH", "incorrect_address": "CCV_MISMATCH",
}

DECLINE_STATUS = {
    "insufficient_funds": "INSUFFICIENT_FUNDS", "do_not_honor": "DO_NOT_HONOR",
    "fraudulent": "DECLINED", "lost_card": "DECLINED", "stolen_card": "DECLINED",
    "pickup_card": "DECLINED", "generic_decline": "DECLINED",
    "card_velocity_exceeded": "DECLINED", "transaction_not_allowed": "DECLINED",
    "call_issuer": "DECLINED", "card_not_supported": "DECLINED",
    "currency_not_supported": "DECLINED",
}

STATUS_STYLE = {
    "LIVE": "bold #22c55e", "3DS": "bold #4ade80",
    "DECLINED": "#f97316", "INSUFFICIENT_FUNDS": "#f97316",
    "DO_NOT_HONOR": "#f97316", "CCV_MISMATCH": "#facc15",
    "PROCESSING_ERROR": "#f97316", "RATE_LIMIT": "#facc15",
    "INVALID": "#ef4444", "EXPIRED": "#ef4444", "BAD_KEY": "#ef4444",
    "UNKNOWN": "#64748b", "NET_ERROR": "#64748b",
}

STATUS_LABEL = {
    "LIVE": "LIVE", "3DS": "3DS REQ", "DECLINED": "DECLINED",
    "INSUFFICIENT_FUNDS": "NO FUNDS", "DO_NOT_HONOR": "DO NOT HONOR",
    "CCV_MISMATCH": "CCV MISMATCH", "EXPIRED": "EXPIRED", "INVALID": "INVALID",
    "PROCESSING_ERROR": "PROC ERR", "RATE_LIMIT": "RATE LIMIT",
    "BAD_KEY": "BAD KEY", "NET_ERROR": "NET ERR", "UNKNOWN": "UNKNOWN",
}

LIVE_STATUSES = {"LIVE", "3DS"}


def classify(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, serr.CardError):
        err = (getattr(exc, "json_body", None) or {}).get("error", {}) or {}
        code = getattr(exc, "code", None) or err.get("code") or ""
        decline = getattr(exc, "decline_code", None) or err.get("decline_code") or ""
        msg = err.get("message") or getattr(exc, "user_message", "") or str(exc)
        if code in CARD_ERROR_STATUS:
            return CARD_ERROR_STATUS[code], msg
        if code == "card_declined":
            return DECLINE_STATUS.get(decline, "DECLINED"), msg
        if code == "processing_error":
            return "PROCESSING_ERROR", msg
        return "DECLINED", msg
    if isinstance(exc, serr.RateLimitError):
        return "RATE_LIMIT", "زۆر داواکاری — هێزی هاوکات کەم بکە"
    if isinstance(exc, serr.AuthenticationError):
        return "BAD_KEY", "کلیل ڕەتکرایەوە"
    if isinstance(exc, (serr.APIConnectionError, TimeoutError)):
        return "NET_ERROR", "پەیوەندی بە Stripe نەکرا"
    return "UNKNOWN", f"{type(exc).__name__}: {exc}"


# --------------------------------------------------------------------------
# Verification  (no timeout kwarg — stripe >= 17 rejects it)
# --------------------------------------------------------------------------
def check_card(card: dict, api_key: str, mode: str = "setup") -> dict:
    started = time.perf_counter()
    number = card["number"]
    meta = bin_lookup(number) or {}

    result = {
        "number": number,
        "exp": f'{int(card["exp_month"]):02d}/{int(card["exp_year"]) % 100:02d}',
        "cvc": card["cvc"],
        "brand": meta.get("brand") or infer_brand(number),
        "type": meta.get("type", ""),
        "bank": meta.get("bank", ""),
        "country": meta.get("country", ""),
        "level": meta.get("level", ""),
        "status": "UNKNOWN", "message": "", "latency_ms": 0, "ref": "",
    }

    if not luhn_valid(number):
        result["status"] = "INVALID"
        result["message"] = "Luhn هەڵە (بێ داواکاری)"
        return result

    payload = {
        "number": number,
        "exp_month": int(card["exp_month"]),
        "exp_year": int(card["exp_year"]),
        "cvc": str(card["cvc"]),
    }

    try:
        if mode == "setup":
            si = stripe.SetupIntent.create(
                payment_method_types=["card"],
                payment_method_data={"type": "card", "card": payload},
                confirm=True, usage="off_session",
                api_key=api_key,
            )
            result["status"] = "3DS" if si.status == "requires_action" else "LIVE"
            result["message"] = f"SetupIntent {si.status}"
            result["ref"] = si.id
        else:
            pm = stripe.PaymentMethod.create(
                type="card", card=payload, api_key=api_key,
            )
            result["status"] = "LIVE"
            result["message"] = f"attach · {pm.card.brand} {pm.card.funding}"
            result["ref"] = pm.id
    except Exception as exc:  # noqa: BLE001
        result["status"], result["message"] = classify(exc)
    finally:
        result["latency_ms"] = round((time.perf_counter() - started) * 1000)
    return result


# --------------------------------------------------------------------------
# Terminal rendering (responsive)
# --------------------------------------------------------------------------
def show_banner() -> None:
    console.print(Align.center(render_logo()))
    console.print(Align.center(
        Text("STRIPE CARD CHECKER · private build", style="dim #6d28d9")))
    console.print()


def show_bin_table() -> None:
    table = Table(box=box.SIMPLE, show_header=True, header_style="bold #6d28d9",
                  pad_edge=False)
    table.add_column("BIN", style="#a78bfa", no_wrap=True)
    table.add_column("بانک", no_wrap=True)
    if console.width >= 60:
        table.add_column("براند", no_wrap=True)
        table.add_column("وڵات", no_wrap=True)
    for prefix, meta in BIN_DB.items():
        row = [prefix, meta["bank"]]
        if console.width >= 60:
            row += [meta["brand"].upper(), meta["country"]]
        table.add_row(*row)
    console.print(Panel(table, title="[#8b5cf6]BIN ـەکانی ئامادە[/]",
                        border_style="#4c1d95", box=box.ROUNDED))


def visible_rows() -> int:
    return max(6, console.height - 14)


def build_view(rows: list[dict], counts: Counter, total: int, elapsed: float,
               cfg: dict) -> Group:
    wide = console.width >= WIDE

    head = Text()
    head.append("BIN ", style="dim")
    head.append(cfg.get("bin") or "کۆمبۆ", style="bold #a78bfa")
    head.append("  w", style="dim")
    head.append(str(cfg["workers"]), style="#a78bfa")
    head.append("  ", style="dim")
    head.append(f"{len(rows)}/{total}", style="bold #e7eef8")

    table = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False,
                  header_style="bold #556070", show_edge=False)

    if wide:
        for name, justify, width in (
            ("#", "right", 4), ("کارت", "left", 21), ("EXP", "left", 6),
            ("CVC", "left", 5), ("براند", "left", 8), ("بانک", "left", 16),
            ("وڵات", "left", 5), ("دۆخ", "left", 15), ("وەڵام", "left", 34),
            ("ms", "right", 6),
        ):
            table.add_column(name, justify=justify, width=width, no_wrap=True)
    else:
        table.add_column("#", justify="right", width=3, no_wrap=True)
        table.add_column("کارت", width=19, no_wrap=True)
        table.add_column("دۆخ / وەڵام", no_wrap=True, overflow="ellipsis")

    limit = visible_rows()
    start_index = max(0, len(rows) - limit)
    for offset, res in enumerate(rows[start_index:], start=start_index + 1):
        style = STATUS_STYLE.get(res["status"], "white")
        label = STATUS_LABEL.get(res["status"], res["status"])

        if wide:
            table.add_row(
                Text(str(offset), style="dim"),
                Text(spaced(res["number"]), style="bold #dbe4f0"),
                Text(res["exp"], style="dim"),
                Text(res["cvc"], style="dim"),
                Text((res["brand"] or "").upper(), style="#8ea2b8"),
                Text(res["bank"] or "—", style="#8ea2b8"),
                Text(res["country"] or "—", style="#8ea2b8"),
                Text(label, style=style),
                Text((res["message"] or "")[:34], style="#6f7d90"),
                Text(f'{res["latency_ms"]}', style="dim"),
            )
        else:
            cell = Text()
            cell.append(label, style=style)
            cell.append("\n" + (res["message"] or "")[:26], style="#6f7d90")
            table.add_row(
                Text(str(offset), style="dim"),
                Text(spaced(res["number"]), style="bold #dbe4f0"),
                cell,
            )

    live = counts["LIVE"] + counts["3DS"]
    declined = sum(counts[s] for s in
                   ("DECLINED", "INSUFFICIENT_FUNDS", "DO_NOT_HONOR",
                    "CCV_MISMATCH", "PROCESSING_ERROR", "RATE_LIMIT"))
    stats = Text()
    stats.append(" live ", style="dim")
    stats.append(str(live), style="bold #22c55e")
    stats.append("  decl ", style="dim")
    stats.append(str(declined), style="#f97316")
    stats.append("  inv ", style="dim")
    stats.append(str(counts["INVALID"] + counts["EXPIRED"]), style="#ef4444")
    if console.width >= 50:
        stats.append("  rate ", style="dim")
        stats.append(f"{len(rows) / elapsed:.1f}/s" if elapsed else "—",
                     style="#8b5cf6")

    return Group(head, table, stats)


def run_job(cards: list[dict], api_key: str, mode: str, workers: int,
            cfg: dict) -> list[dict]:
    results: list[dict] = []
    counts: Counter = Counter()
    started = time.perf_counter()

    with Live(console=console, refresh_per_second=6, vertical_overflow="visible",
              transient=False) as live:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(check_card, c, api_key, mode) for c in cards]
            for future in as_completed(futures):
                try:
                    res = future.result()
                except Exception as exc:  # noqa: BLE001
                    res = {"number": "—", "exp": "—", "cvc": "—", "brand": "",
                           "bank": "", "country": "", "status": "UNKNOWN",
                           "message": str(exc), "latency_ms": 0}
                results.append(res)
                counts[res["status"]] += 1
                live.update(build_view(results, counts, len(cards),
                                       time.perf_counter() - started, cfg))
        live.update(build_view(results, counts, len(cards),
                               time.perf_counter() - started, cfg))

    return results


def show_summary(results: list[dict], elapsed: float) -> None:
    counts = Counter(r["status"] for r in results)
    live_count = counts["LIVE"] + counts["3DS"]
    declined = sum(counts[s] for s in
                   ("DECLINED", "INSUFFICIENT_FUNDS", "DO_NOT_HONOR",
                    "CCV_MISMATCH", "PROCESSING_ERROR", "RATE_LIMIT"))

    body = Text()
    body.append(f"کۆی گشتی   {len(results)}\n", style="#c3cddb")
    body.append(f"live       {live_count}\n", style="bold #22c55e")
    body.append(f"declined   {declined}\n", style="#f97316")
    body.append(f"invalid    {counts['INVALID'] + counts['EXPIRED']}\n", style="#ef4444")
    body.append(f"کات        {elapsed:.1f}s\n", style="dim")
    body.append(f"خێرایی     {len(results) / elapsed:.1f} کارت/چرکە" if elapsed else "",
                style="dim")
    console.print(Panel(body, title="[#8b5cf6]کورتەی ئەنجام[/]",
                        border_style="#4c1d95", box=box.ROUNDED))


# --------------------------------------------------------------------------
# Key gate
# --------------------------------------------------------------------------
def key_gate() -> str:
    while True:
        key = Prompt.ask(
            "  [bold #a78bfa]Stripe secret key[/] [dim](sk_live_… / sk_test_…)[/]",
            password=True, console=console,
        ).strip()

        if not key.startswith(("sk_", "rk_")):
            console.print("  [#ef4444]کلیل دەبێت بە sk_ یان rk_ دەست پێ بکات[/]")
            continue

        try:
            with console.status("[#a78bfa]کلیل دەپشکنرێت…[/]", spinner="dots"):
                stripe.Balance.retrieve(api_key=key)
        except serr.AuthenticationError:
            console.print("  [#ef4444]کلیلەکە هەڵەیە یان هەڵوەشێنراوە[/]")
            continue
        except serr.APIConnectionError:
            console.print("  [#ef4444]پەیوەندی بە Stripe نەکرا[/]")
            continue
        except serr.InvalidRequestError as exc:
            if "permission" not in str(exc).lower():
                console.print(f"  [#ef4444]{exc}[/]")
                continue
        except Exception as exc:  # noqa: BLE001
            console.print(f"  [#ef4444]{type(exc).__name__}: {exc}[/]")
            continue

        console.print(f"  [#22c55e]✓ کلیل پەسەندکرا[/] [dim]({'LIVE' if '_live_' in key else 'TEST'})[/]\n")
        return key


# --------------------------------------------------------------------------
# Config prompts
# --------------------------------------------------------------------------
def ask_bin() -> str:
    show_bin_table()
    while True:
        raw = Prompt.ask("  BIN [dim](0 = بینینەوە)[/]", default="414720",
                         console=console).strip()
        if raw == "0":
            show_bin_table()
            continue
        if re.fullmatch(r"\d{4,12}", raw):
            return raw
        console.print("  [#ef4444]BIN دەبێت 4–12 ژمارە بێت[/]")


def ask_count() -> int:
    while True:
        value = IntPrompt.ask("  ژمارەی کارت", default=10, console=console)
        if 1 <= value <= 500:
            return value
        console.print("  [#ef4444]لە نێوان 1 و 500 بێت[/]")


def ask_workers() -> int:
    while True:
        value = IntPrompt.ask("  هێزی هاوکات", default=5, console=console)
        if 1 <= value <= 20:
            return value
        console.print("  [#ef4444]لە نێوان 1 و 20 بێت[/]")


def ask_mode() -> str:
    return Prompt.ask("  شێواز", choices=["setup", "pm"], default="setup",
                      console=console)


def ask_expiry() -> tuple[str, str | None]:
    mode = Prompt.ask("  بەسەرهات", choices=["random", "fixed"], default="random",
                      console=console)
    if mode == "fixed":
        fixed = Prompt.ask("  بەروار (MM/YY)", default="12/29", console=console)
        return mode, fixed
    return mode, None


def ask_combos() -> list[dict]:
    console.print("  [dim]هەر دێڕێک: number|MM|YY|CVC — دێڕی بەتاڵ بۆ کۆتایی[/]")
    lines: list[str] = []
    while True:
        line = Prompt.ask("  >", default="", console=console)
        if not line.strip():
            break
        lines.append(line)
    cards = parse_combos("\n".join(lines))
    if not cards:
        raise ValueError("هیچ کۆمبۆیەکی ڕاست نەخوێندرایەوە")
    return cards


# --------------------------------------------------------------------------
# Save
# --------------------------------------------------------------------------
def save_results(results: list[dict]) -> None:
    choice = Prompt.ask("  پاشەکەوتکردن", choices=["csv", "json", "no"],
                        default="no", console=console)
    if choice == "no":
        return

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if choice == "csv":
        path = f"hama-castro-{stamp}.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh, delimiter="|")
            writer.writerow(["number", "exp", "cvc", "brand", "bank",
                             "country", "status", "message", "latency_ms"])
            for r in results:
                writer.writerow([r["number"], r["exp"], r["cvc"], r["brand"],
                                 r["bank"], r["country"], r["status"],
                                 r["message"], r["latency_ms"]])
    else:
        path = f"hama-castro-{stamp}.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=2)

    console.print(f"  [#22c55e]✓ پاشەکەوتکرا:[/] {path}\n")


def save_live_only(results: list[dict]) -> None:
    live = [r for r in results if r["status"] in LIVE_STATUSES]
    if not live:
        console.print("  [dim]هیچ کارتێکی live نەبوو[/]\n")
        return
    path = f"hama-castro-live-{datetime.now():%Y%m%d-%H%M%S}.txt"
    with open(path, "w", encoding="utf-8") as fh:
        for r in live:
            fh.write(f'{r["number"]}|{r["exp"]}|{r["cvc"]}\n')
    console.print(f"  [#22c55e]✓ {len(live)} کارتی live پاشەکەوتکرا:[/] {path}\n")


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------
def interactive_session(api_key: str) -> None:
    while True:
        console.print(Panel(
            Text.from_markup(
                "[#a78bfa]1[/] دروستکردن بە BIN\n"
                "[#a78bfa]2[/] لکاندنی کۆمبۆی ئامادە\n"
                "[#a78bfa]3[/] گۆڕینی کلیل\n"
                "[#a78bfa]0[/] دەرچوون"
            ),
            title="[#8b5cf6]مێنیو[/]", border_style="#4c1d95", box=box.ROUNDED,
        ))

        choice = Prompt.ask("  هەڵبژاردە", choices=["0", "1", "2", "3"],
                            default="1", console=console)

        if choice == "0":
            console.print("\n  [#8b5cf6]HAMA CASTRO[/] · بەخێربێیتەوە\n")
            return
        if choice == "3":
            api_key = key_gate()

        try:
            if choice == "2":
                cards = ask_combos()
                cfg = {"bin": None, "mode": ask_mode()}
            else:
                bin_prefix = ask_bin()
                count = ask_count()
                expiry_mode, fixed = ask_expiry()
                cfg = {"bin": bin_prefix, "mode": ask_mode()}
                cards = generate_cards(bin_prefix, count, expiry_mode, fixed)
        except ValueError as exc:
            console.print(f"  [#ef4444]{exc}[/]\n")
            continue

        cfg["workers"] = ask_workers()
        console.print()

        started = time.perf_counter()
        results = run_job(cards, api_key, cfg["mode"], cfg["workers"], cfg)
        elapsed = time.perf_counter() - started

        console.print()
        show_summary(results, elapsed)
        save_live_only(results)
        save_results(results)


def cli_session(args: argparse.Namespace) -> int:
    api_key = args.key or os.getenv("STRIPE_SECRET_KEY") or ""
    if not api_key:
        api_key = key_gate()

    if args.combo:
        with open(args.combo, encoding="utf-8") as fh:
            cards = parse_combos(fh.read())
        cfg = {"bin": None, "mode": args.mode, "workers": args.workers}
    else:
        cards = generate_cards(args.bin, args.count,
                               "fixed" if args.fixed_expiry else "random",
                               args.fixed_expiry)
        cfg = {"bin": args.bin, "mode": args.mode, "workers": args.workers}

    if args.json:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(check_card, c, api_key, args.mode) for c in cards]
            for future in as_completed(futures):
                print(json.dumps(future.result(), ensure_ascii=False))
        return 0

    console.print()
    started = time.perf_counter()
    results = run_job(cards, api_key, args.mode, args.workers, cfg)
    elapsed = time.perf_counter() - started
    console.print()
    show_summary(results, elapsed)
    save_live_only(results)
    return 0


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="HAMA CASTRO · Stripe card checker")
    parser.add_argument("-b", "--bin", help="BIN prefix, e.g. 414720")
    parser.add_argument("-n", "--count", type=int, default=10)
    parser.add_argument("-w", "--workers", type=int, default=5)
    parser.add_argument("-k", "--key", help="Stripe secret key (asked if missing)")
    parser.add_argument("--mode", choices=["setup", "pm"], default="setup")
    parser.add_argument("--combo", help="file with combos number|mm|yy|cvc")
    parser.add_argument("--fixed-expiry", help="MM/YY instead of random")
    parser.add_argument("--json", action="store_true", help="raw JSON lines")
    args = parser.parse_args()

    console.clear()
    show_banner()

    try:
        if args.bin or args.combo:
            return cli_session(args)
        api_key = key_gate()
        interactive_session(api_key)
        return 0
    except (KeyboardInterrupt, EOFError):
        console.print("\n  [dim]هەڵوەشێنرا[/]\n")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())