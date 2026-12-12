#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VOLA — Flash USDT deployer  ·  TRON Nile Testnet
"""

import os
import sys
import json
import stat
import time
import shutil
import getpass
import platform
import subprocess
import urllib.request
from pathlib import Path
from decimal import Decimal, InvalidOperation

try:
    from tronpy import Tron
    from tronpy.keys import PrivateKey, is_base58check_address, to_base58check_address
    from tronpy.providers import HTTPProvider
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

HOST = "https://nile.trongrid.io"
DECIMALS = 6
FEE_DEPLOY = 1_500_000_000
FEE_MINT = 300_000_000

SOLC_VERSION = "0.8.17"
SOLC_CACHE = Path.home() / ".vola"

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


# ─────────────────────────── کۆمپایلەر ───────────────────────────
def platform_key() -> str:
    sysname = platform.system().lower()
    mach = platform.machine().lower()
    if sysname == "windows":
        return "windows-amd64"
    if sysname == "darwin":
        return "macos-aarch64" if mach in ("arm64", "aarch64") else "macos-amd64"
    if sysname == "linux":
        return "linux-aarch64" if mach in ("arm64", "aarch64") else "linux-amd64"
    raise RuntimeError(f"سیستمی پشتگیری نەکراو: {sysname}")


def ensure_solc() -> str:
    """سولک لە PATH، ئەگەناکۆ دابەزاندنی فایلی فەرمی و کاشکردنی."""
    found = shutil.which("solc")
    if found:
        try:
            v = subprocess.run([found, "--version"], capture_output=True, text=True).stdout
            if SOLC_VERSION in v:
                ok(f"solc {SOLC_VERSION} لە سیستم بەکارهێنرا")
                return found
        except Exception:
            pass

    exe = SOLC_CACHE / ("solc-" + SOLC_VERSION + ".exe" if os.name == "nt" else "solc-" + SOLC_VERSION)
    if exe.exists() and exe.stat().st_size > 1_000_000:
        return str(exe)

    SOLC_CACHE.mkdir(parents=True, exist_ok=True)
    plat = platform_key()
    line(f"دابەزاندنی solc {SOLC_VERSION} ({plat}) ...")

    with urllib.request.urlopen(f"https://binaries.soliditylang.org/{plat}/list.json", timeout=60) as r:
        listing = json.load(r)
    entry = listing.get("releases", {}).get(SOLC_VERSION)
    if not entry:
        raise RuntimeError(f"solc {SOLC_VERSION} بۆ {plat} بەردەست نییە")

    url = f"https://binaries.soliditylang.org/{plat}/{entry}"
    tmp = exe.parent / (exe.name + ".part")
    with urllib.request.urlopen(url, timeout=180) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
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
    proc = subprocess.run([exe, "--standard-json"], input=payload,
                          capture_output=True, text=True, encoding="utf-8")
    if not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip()[:600] or "solc هیچ دەرچوونێکی نەدا")
    out = json.loads(proc.stdout)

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
        if is_base58check_address(a) and a.startswith("T"):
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


# ─────────────────────────── زنجیرە ───────────────────────────
def wait_receipt(client, txid: str, timeout: int = 180):
    start = time.time()
    while time.time() - start < timeout:
        try:
            info = client.trx.get_transaction_info(txid)
        except Exception:
            info = None
        if info and info.get("id"):
            return info
        time.sleep(3)
    return None


def sign_and_send(client, tx, pk) -> str:
    signed = client.trx.sign(tx, pk.raw_key)
    res = client.trx.broadcast(signed)
    if not res or not res.get("result"):
        raise RuntimeError(f"بڵاوکردنەوە شکست هێنا: {res}")
    return signed["txID"]


# ─────────────────────────── سەرەکی ───────────────────────────
def main():
    banner()

    pk_hex = ask_private_key()
    pk = PrivateKey(bytes.fromhex(pk_hex))
    owner = pk.public_key.to_base58check_address()
    ok(f"ئەدرێسی خۆت: {C['b']}{owner}{C['x']}")

    client = Tron(HTTPProvider(endpoint_uri=HOST))

    try:
        bal = client.trx.get_balance(owner) / 1_000_000
        res = client.trx.get_account_resource(owner)
    except Exception as e:
        err(f"نەتوانرا زانیاری ئەکاونت بهێنرێت: {e}")
        return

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

    from tronpy.contract import Contract

    line("دیپلۆیکردن ...")
    try:
        contract = Contract(name="FlashUSDT", abi=abi, bytecode=bytecode,
                            client=client, owner=owner)
        try:
            tx = contract.deploy(fee_limit=FEE_DEPLOY, call_value=0)
        except TypeError:
            tx = contract.deploy()
        txid = sign_and_send(client, tx, pk)
    except Exception as e:
        err(f"دیپلۆی شکست هێنا: {e}")
        return

    line(f"tx: {txid}")
    info = wait_receipt(client, txid)
    if not info or info.get("receipt", {}).get("result") != "SUCCESS":
        err("دیپلۆی سەرکەوتوو نەبوو.")
        if info:
            err(f"ئەنجام: {info.get('receipt', {}).get('result')}")
        return

    token = to_base58check_address(info["contract_address"])
    print()
    ok("کۆنتڕاکت دیپلۆی کرا")
    print(f"{C['g']}      {C['b']}{token}{C['x']}\n")

    tc = client.get_contract(token)

    def do_mint(to: str, raw: int) -> bool:
        try:
            tx = tc.functions.mint(to, raw, fee_limit=FEE_MINT)
        except TypeError:
            tx = tc.functions.mint(to, raw)
        r = wait_receipt(client, sign_and_send(client, tx, pk))
        return bool(r) and r.get("receipt", {}).get("result") == "SUCCESS"

    line(f"mintکردنی {amount:,.6f} USDT ...")
    if do_mint(recipient, raw_amount):
        ok("mint سەرکەوتوو بوو")
    else:
        err("mint شکست هێنا (لەوانەیە energy کەم بێت)")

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