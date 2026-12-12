#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VOLA — Flash USDT deployer  ·  TRON Nile Testnet
تەواو بە خۆیی: کۆمپایل، دروستکردنی ترانزاکشن، واژوو و بڵاوکردنەوە.
"""

import os
import sys
import json
import stat
import time
import shutil
import getpass
import hashlib
import platform
import subprocess
from pathlib import Path
from decimal import Decimal, InvalidOperation

try:
    import requests
    from ecdsa import SigningKey, VerifyingKey, SECP256k1
    from ecdsa.util import sigencode_string, sigdecode_string
    from Crypto.Hash import keccak
except ImportError as e:
    print("\n  پێویستە:  pip install -r requirements.txt")
    print(f"  ({e})\n")
    sys.exit(1)


# ─────────────────────────── ڕەنگ و لۆگۆ ───────────────────────────
if os.name == "nt":
    os.system("")

C = {"c": "\033[96m", "m": "\033[95m", "g": "\033[92m",
     "y": "\033[93m", "r": "\033[91m", "d": "\033[90m",
     "b": "\033[1m", "x": "\033[0m"}

LOGO = r"""
 ██╗   ██╗ ██████╗ ██╗      █████╗ 
 ██║   ██║██╔═══██╗██║     ██╔══██╗
 ██║   ██║██║   ██║██║     ███████║
 ╚██╗ ██╔╝██║   ██║██║     ██╔══██║
  ╚████╔╝ ╚██████╔╝███████╗██║  ██║
   ╚═══╝   ╚═════╝ ╚══════╝╚═╝  ╚═╝
"""

API = "https://nile.trongrid.io"
DECIMALS = 6
FEE_DEPLOY = 1_500_000_000
FEE_MINT = 300_000_000
SOLC_VERSION = "0.8.17"
SOLC_CACHE = Path.home() / ".vola"
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

SESSION = requests.Session()
SESSION.headers["Content-Type"] = "application/json"

CONTRACT_SOURCE = r"""
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.17;

interface ITRC20 {
    function totalSupply() external view returns (uint256);
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
    function allowance(address owner, address spender) external view returns (uint256);
    function approve(address spender, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);
}

interface ITRC20Metadata is ITRC20 {
    function name() external view returns (string memory);
    function symbol() external view returns (string memory);
    function decimals() external view returns (uint8);
}

contract FlashUSDT is ITRC20, ITRC20Metadata {
    string private constant _NAME = "Tether USD";
    string private constant _SYMBOL = "USDT";
    uint8  private constant _DECIMALS = 6;

    uint256 private _totalSupply;
    address public owner;

    mapping(address => uint256) private _balances;
    mapping(address => mapping(address => uint256)) private _allowances;

    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);

    modifier onlyOwner() {
        require(msg.sender == owner, "not owner");
        _;
    }

    constructor() {
        owner = msg.sender;
        emit OwnershipTransferred(address(0), msg.sender);
    }

    function name() external pure override returns (string memory) { return _NAME; }
    function symbol() external pure override returns (string memory) { return _SYMBOL; }
    function decimals() external pure override returns (uint8) { return _DECIMALS; }
    function totalSupply() external view override returns (uint256) { return _totalSupply; }
    function balanceOf(address a) external view override returns (uint256) { return _balances[a]; }
    function allowance(address o, address s) external view override returns (uint256) { return _allowances[o][s]; }

    function transfer(address to, uint256 amount) external override returns (bool) {
        _transfer(msg.sender, to, amount);
        return true;
    }

    function approve(address spender, uint256 amount) external override returns (bool) {
        _allowances[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external override returns (bool) {
        uint256 a = _allowances[from][msg.sender];
        require(a >= amount, "allowance");
        unchecked { _allowances[from][msg.sender] = a - amount; }
        _transfer(from, to, amount);
        return true;
    }

    function mint(address to, uint256 amount) external onlyOwner {
        require(to != address(0), "zero address");
        _totalSupply += amount;
        _balances[to] += amount;
        emit Transfer(address(0), to, amount);
    }

    function burn(uint256 amount) external {
        require(_balances[msg.sender] >= amount, "balance");
        unchecked { _balances[msg.sender] -= amount; }
        _totalSupply -= amount;
        emit Transfer(msg.sender, address(0), amount);
    }

    function transferOwnership(address n) external onlyOwner {
        emit OwnershipTransferred(owner, n);
        owner = n;
    }

    function _transfer(address from, address to, uint256 amount) private {
        require(to != address(0), "zero address");
        require(_balances[from] >= amount, "balance");
        unchecked { _balances[from] -= amount; }
        _balances[to] += amount;
        emit Transfer(from, to, amount);
    }
}
"""


# ─────────────────────────── چاپ ───────────────────────────
def banner():
    print(f"{C['c']}{LOGO}{C['x']}")
    print(f"{C['m']}      ▸ Flash USDT Generator  ·  Nile Testnet{C['x']}")
    print(f"{C['d']}      ─────────────────────────────────────────{C['x']}\n")


def line(m): print(f"{C['d']}  │{C['x']} {m}")
def ok(m):   print(f"{C['g']}  ✓{C['x']} {m}")
def warn(m): print(f"{C['y']}  !{C['x']} {m}")
def err(m):  print(f"{C['r']}  ✗{C['x']} {m}")


# ─────────────────────────── base58 ───────────────────────────
def b58encode(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + out


def b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + raw


def b58check_encode(payload: bytes) -> str:
    chk = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    return b58encode(payload + chk)


def b58check_decode(s: str) -> bytes:
    raw = b58decode(s)
    payload, chk = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != chk:
        raise ValueError("checksum نادروست")
    return payload


def is_address(s: str) -> bool:
    try:
        p = b58check_decode(s)
        return len(p) == 21 and p[0] == 0x41
    except Exception:
        return False


def addr_to_abi32(addr: str) -> str:
    return (b"\x00" * 12 + b58check_decode(addr)[1:]).hex()


# ─────────────────────────── HTTP ───────────────────────────
def rpc(path: str, payload: dict) -> dict:
    try:
        r = SESSION.post(API + path, json=payload, timeout=90)
    except requests.RequestException as e:
        return {"Error": str(e)}
    try:
        return r.json()
    except ValueError:
        return {"Error": f"HTTP {r.status_code}: {r.text[:200]}"}


def decode_err(res: dict) -> str:
    msg = res.get("message", "")
    if isinstance(msg, str) and msg:
        try:
            return bytes.fromhex(msg).decode(errors="replace")
        except ValueError:
            return msg
    return res.get("Error") or res.get("code") or json.dumps(res)[:200]


def download(url: str, dest: Path) -> None:
    with SESSION.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(65536):
                f.write(chunk)
                done += len(chunk)
                if total:
                    pct = done * 100 // total
                    print(f"\r{C['d']}  │{C['x']} {pct:3d}%  {done / 1048576:.1f} MB"
                          f"{' ' * 8}", end="", flush=True)
    print()


# ─────────────────────────── کلیل ───────────────────────────
def derive(priv_hex: str):
    sk = SigningKey.from_string(bytes.fromhex(priv_hex), curve=SECP256k1)
    vk = sk.get_verifying_key()
    k = keccak.new(digest_bits=256)
    k.update(vk.to_string())
    addr = b58check_encode(b"\x41" + k.digest()[-20:])
    return sk, vk, addr


def sign_tx(sk, vk, tx: dict) -> dict:
    if "raw_data_hex" not in tx:
        raise RuntimeError(f"ترانزاکشن بێ raw_data_hex: {decode_err(tx)}")

    digest = hashlib.sha256(bytes.fromhex(tx["raw_data_hex"])).digest()
    sig = sk.sign_digest_deterministic(digest, hashfunc=hashlib.sha256,
                                       sigencode=sigencode_string)
    r, s = sig[:32], int.from_bytes(sig[32:], "big")

    recid = 0
    for i, cand in enumerate(VerifyingKey.from_public_key_recovery_with_digest(
            digest, sig, SECP256k1, hashfunc=hashlib.sha256,
            sigdecode=sigdecode_string)):
        if cand.to_string() == vk.to_string():
            recid = i
            break

    n = SECP256k1.order
    if s > n // 2:
        s = n - s
        recid ^= 1

    out = dict(tx)
    out["signature"] = [(r + s.to_bytes(32, "big") + bytes([27 + recid])).hex()]
    return out


def send(sk, vk, tx: dict) -> str:
    signed = sign_tx(sk, vk, tx)
    res = rpc("/wallet/broadcasttransaction", signed)
    if not res.get("result"):
        raise RuntimeError(decode_err(res))
    return signed["txID"]


def wait_receipt(txid: str, timeout: int = 180):
    start = time.time()
    while time.time() - start < timeout:
        info = rpc("/wallet/gettransactioninfobyid", {"value": txid})
        if info.get("id"):
            return info
        time.sleep(3)
    return None


# ─────────────────────────── کۆمپایلەر ───────────────────────────
def platform_key() -> str:
    s, m = platform.system().lower(), platform.machine().lower()
    if s == "windows":
        return "windows-amd64"
    if s == "darwin":
        return "macos-aarch64" if m in ("arm64", "aarch64") else "macos-amd64"
    if s == "linux":
        return "linux-aarch64" if m in ("arm64", "aarch64") else "linux-amd64"
    raise RuntimeError(f"سیستمی پشتگیری نەکراو: {s}")


def ensure_solc() -> str:
    found = shutil.which("solc")
    if found:
        try:
            v = subprocess.run([found, "--version"], capture_output=True, text=True).stdout
            if SOLC_VERSION in v:
                ok(f"solc {SOLC_VERSION} لە سیستم بەکارهێنرا")
                return found
        except Exception:
            pass

    exe = SOLC_CACHE / ("solc-" + SOLC_VERSION + (".exe" if os.name == "nt" else ""))
    if exe.exists() and exe.stat().st_size > 1_000_000:
        return str(exe)

    SOLC_CACHE.mkdir(parents=True, exist_ok=True)
    plat = platform_key()
    line(f"دابەزاندنی solc {SOLC_VERSION} ({plat}) ...")

    try:
        entry = SESSION.get(
            f"https://binaries.soliditylang.org/{plat}/list.json", timeout=60
        ).json().get("releases", {}).get(SOLC_VERSION)
    except (requests.RequestException, ValueError) as e:
        raise RuntimeError(f"نەتوانرا لیستی وەشانەکان بهێنرێت: {e}")

    if not entry:
        raise RuntimeError(f"solc {SOLC_VERSION} بۆ {plat} بەردەست نییە")

    tmp = exe.parent / (exe.name + ".part")
    download(f"https://binaries.soliditylang.org/{plat}/{entry}", tmp)
    if tmp.stat().st_size < 1_000_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("فایلی داگرتوو زۆر بچووکە")
    tmp.replace(exe)
    if os.name != "nt":
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    ok("solc دابەزرا و کاش کرا")
    return str(exe)


def compile_contract():
    exe = ensure_solc()
    payload = json.dumps({
        "language": "Solidity",
        "sources": {"FlashUSDT.sol": {"content": CONTRACT_SOURCE}},
        "settings": {
            "optimizer": {"enabled": True, "runs": 200},
            "evmVersion": "istanbul",
            "outputSelection": {"*": {"*": ["abi", "evm.bytecode.object"]}},
        },
    })
    p = subprocess.run([exe, "--standard-json"], input=payload,
                       capture_output=True, text=True, encoding="utf-8")
    if not p.stdout.strip():
        raise RuntimeError(p.stderr.strip()[:600] or "solc هیچ دەرچوونێکی نەدا")

    out = json.loads(p.stdout)
    errs = [e for e in out.get("errors", []) if e.get("severity") == "error"]
    if errs:
        raise RuntimeError(errs[0].get("formattedMessage", "هەڵەی کۆمپایل").strip())

    c = out["contracts"]["FlashUSDT.sol"]["FlashUSDT"]
    return c["abi"], c["evm"]["bytecode"]["object"]


# ─────────────────────────── داخڵکردن ───────────────────────────
def ask_private_key() -> str:
    while True:
        raw = getpass.getpass(f"{C['c']}  ▸ کلیلێ تایبەت (نەبینراو): {C['x']}").strip()
        raw = raw[2:] if raw.lower().startswith("0x") else raw
        if len(raw) == 64:
            try:
                bytes.fromhex(raw)
                return raw
            except ValueError:
                pass
        err("کلیل دەبێت ٦٤ پیتێ هێکس بێت.")


def ask_address() -> str:
    while True:
        a = input(f"{C['c']}  ▸ ئەدرێسی وەرگر (T...): {C['x']}").strip()
        if is_address(a):
            return a
        err("ئەدرێس نادروستە.")


def ask_amount() -> Decimal:
    while True:
        s = input(f"{C['c']}  ▸ بڕی USDT: {C['x']}").strip().replace(",", "")
        try:
            d = Decimal(s)
            if d > 0:
                return d
        except InvalidOperation:
            pass
        err("ژمارەیەکی دروست بنووسە.")


def confirm(q: str) -> bool:
    return input(f"{C['y']}  ? {q} [y/N]: {C['x']}").strip().lower() in ("y", "yes", "بەڵێ")


# ─────────────────────────── سەرەکی ───────────────────────────
def main():
    banner()

    sk, vk, owner = derive(ask_private_key())
    ok(f"ئەدرێسی خۆت: {C['b']}{owner}{C['x']}")

    acc = rpc("/wallet/getaccount", {"address": owner, "visible": True})
    res = rpc("/wallet/getaccountresource", {"address": owner, "visible": True})
    bal = acc.get("balance", 0) / 1_000_000
    energy = (res.get("EnergyLimit", 0) or 0) - (res.get("EnergyUsed", 0) or 0)

    line(f"باڵانس: {C['b']}{bal:,.2f} TRX{C['x']}")
    line(f"Energy: {C['b']}{energy:,}{C['x']}")
    if energy < 900_000:
        warn("Energy کەمە — لە TronLink بۆ Stake ▸ Energy نزیکەی ١٥٠ TRX stake بکە.")
        warn("بۆ Bandwidthیش نزیکەی ٤٠ TRX، ئەگەناکۆ دیپلۆی شکست دەهێنێت.")
    if bal < 1:
        warn("باڵانس کەمە — لە https://nileex.io پڕی بکەوە.")

    print()
    recipient = ask_address()
    amount = ask_amount()
    raw_amount = int(amount * (10 ** DECIMALS))

    print()
    line(f"وەرگر: {C['b']}{recipient}{C['x']}")
    line(f"بڕ: {C['b']}{amount:,.6f} USDT{C['x']}")
    line("شبکە: Nile Testnet")
    print()
    if not confirm("دەست بکە بە دیپلۆیکردن؟"):
        print("  پاشگەزبوویتەوە.")
        return

    print()
    line("کۆمپایلکردن ...")
    try:
        abi, bytecode = compile_contract()
    except Exception as e:
        err(f"کۆمپایل شکست هێنا: {e}")
        return
    ok(f"کۆمپایل تەواو ({len(bytecode) // 2:,} بایت)")

    line("دیپلۆیکردن ...")
    body = {
        "visible": True,
        "owner_address": owner,
        "name": "FlashUSDT",
        "bytecode": bytecode,
        "parameter": "",
        "call_value": 0,
        "consume_user_resource_percent": 100,
        "origin_energy_limit": 10_000_000,
        "fee_limit": FEE_DEPLOY,
    }
    tx = {}
    for abi_str in (json.dumps(abi), json.dumps({"entrys": abi})):
        body["abi"] = abi_str
        r = rpc("/wallet/createsmartcontract", body)
        if r.get("txID"):
            tx = r
            break
    if not tx:
        err(f"دروستکردنی ترانزاکشنی دیپلۆی شکست هێنا: {decode_err(r)}")
        return

    try:
        txid = send(sk, vk, tx)
    except Exception as e:
        err(f"دیپلۆی شکست هێنا: {e}")
        return

    line(f"tx: {txid}")
    info = wait_receipt(txid)
    if not info or info.get("receipt", {}).get("result") != "SUCCESS":
        err("دیپلۆی سەرکەوتوو نەبوو.")
        if info:
            err(f"ئەنجام: {info.get('receipt', {}).get('result')}")
        return

    token = b58check_encode(bytes.fromhex(info["contract_address"]))
    print()
    ok("کۆنتڕاکت دیپلۆی کرا")
    print(f"{C['g']}      {C['b']}{token}{C['x']}\n")

    def do_mint(to: str, raw: int) -> bool:
        b = {
            "visible": True,
            "owner_address": owner,
            "contract_address": token,
            "function_selector": "mint(address,uint256)",
            "parameter": addr_to_abi32(to) + raw.to_bytes(32, "big").hex(),
            "fee_limit": FEE_MINT,
            "call_value": 0,
        }
        r = rpc("/wallet/triggersmartcontract", b)
        if not r.get("result", {}).get("result"):
            err(decode_err(r.get("result", r)))
            return False
        try:
            tid = send(sk, vk, r["transaction"])
        except Exception as e:
            err(f"بڵاوکردنەوە شکست هێنا: {e}")
            return False
        rec = wait_receipt(tid)
        if rec and rec.get("receipt", {}).get("result") == "SUCCESS":
            return True
        err(f"ئەنجام: {(rec or {}).get('receipt', {}).get('result', 'نەزانراو')}")
        return False

    line(f"mintکردنی {amount:,.6f} USDT ...")
    if do_mint(recipient, raw_amount):
        ok("mint سەرکەوتوو بوو")

    while confirm("mintکردنی بڕێکی تر؟"):
        more = ask_amount()
        if do_mint(recipient, int(more * (10 ** DECIMALS))):
            ok(f"{more:,.6f} USDT زیادکرا")

    print()
    print(f"{C['d']}  ─────────────────────────────────────────{C['x']}")
    line(f"Token: {C['b']}{token}{C['x']}")
    line(f"Tronscan: https://nile.tronscan.org/#/token20/{token}")
    line("لە جزدان: Add Token ▸ Custom Token ▸ ئەم ئەدرێسە")
    print()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n  هەڵوەشێنرایەوە.")