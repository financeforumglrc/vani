"""Mesh VPN detection (0.45.0): Tailscale / ZeroTier installed? Their private IPs can reach Deep's phone server
from anywhere without Cloudflare tunnels. Read-only detection — nothing is installed or changed automatically."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


def _run(cmd: list[str], timeout: float = 3.0) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _find(names: list[str], extra: list[str] | None = None) -> str:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for p in (extra or []):
        if Path(p).is_file():
            return p
    return ""


def detect() -> dict:
    out = {"tailscale": {"installed": False, "ips": [], "online": False}, "zerotier": {"installed": False, "ips": []},
           "recommended": ""}
    ts = _find(["tailscale", "tailscale.exe"], [r"C:\Program Files\Tailscale\tailscale.exe",
                                               r"C:\Program Files (x86)\Tailscale\tailscale.exe"])
    if ts:
        out["tailscale"]["installed"] = True
        ips = [x.strip() for x in _run([ts, "ip", "-4"]).splitlines() if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", x.strip())]
        out["tailscale"]["ips"] = ips
        st = _run([ts, "status", "--json"])
        out["tailscale"]["online"] = "Online" in st and bool(re.search(r'"Online"\s*:\s*true', st))
        if ips:
            out["recommended"] = "tailscale"
    zt = _find(["zerotier-cli", "zerotier-cli.bat", "zerotier-cli.exe"],
               [r"C:\ProgramData\ZeroTier\One\zerotier-cli.bat", r"C:\Program Files (x86)\ZeroTier\One\zerotier-cli.bat",
                r"C:\Program Files\ZeroTier\One\zerotier-cli.bat"])
    if zt:
        out["zerotier"]["installed"] = True
        txt = _run([zt, "listnetworks"])
        ips = []
        for line in txt.splitlines():
            parts = line.split()
            for tok in parts:
                m = re.match(r"(\d+\.\d+\.\d+\.\d+)/\d+", tok)
                if m and not m.group(1).startswith(("192.168.", "127.")):
                    ips.append(m.group(1))
        out["zerotier"]["ips"] = sorted(set(ips))
        if ips and not out["recommended"]:
            out["recommended"] = "zerotier"
    return out


def urls(port: int = 47830) -> list[dict]:
    info = detect()
    out = []
    for ip in info["tailscale"]["ips"]:
        out.append({"provider": "tailscale", "url": f"http://{ip}:{int(port)}/"})
    for ip in info["zerotier"]["ips"]:
        out.append({"provider": "zerotier", "url": f"http://{ip}:{int(port)}/"})
    return out


VPN_LINKS = {
    "tailscale": "https://tailscale.com/download/windows",
    "zerotier": "https://www.zerotier.com/download/",
}


def guide() -> dict:
    """0.46.0: guided setup text + links (detection only — nothing is installed or joined automatically)."""
    return {
        "links": dict(VPN_LINKS),
        "steps": [
            "1. Tailscale (recommended) ya ZeroTier install karo (links upar).",
            "2. Apne PC par login/join karo; phone par bhi wahi app install karke SAME account/network join karo.",
            "3. Windows par 'tailscale ip -4' chalao (ya ZeroTier network IP) — dashboard yahan automatically detect karega.",
            "4. Phone me VPN on rakho aur browser me http://<vpn-ip>:47830/?token=... kholo (ya QR me link).",
            "5. Chaaho to Cloudflare tunnel off rakho — matlab ghar ke bahar bhi sirf aapke private VPN se Deep khulega.",
        ],
        "vpn_only_tip": "Phone VPN on ho to Cloudflare/public tunnel ki zaroorat nahi; LAN/VPN IP se Deep khulta hai.",
    }


def status(port: int = 47830) -> dict:
    info = detect()
    info["urls"] = urls(port)
    info["guide"] = guide()
    info["any_installed"] = bool(info["tailscale"]["installed"] or info["zerotier"]["installed"])
    return info


def summary(port: int = 47830) -> str:
    info = detect()
    rows = []
    if info["tailscale"]["installed"]:
        rows.append("Tailscale: " + (", ".join(info["tailscale"]["ips"]) if info["tailscale"]["ips"] else "installed (not connected)"))
    if info["zerotier"]["installed"]:
        rows.append("ZeroTier: " + (", ".join(info["zerotier"]["ips"]) if info["zerotier"]["ips"] else "installed (no network)"))
    if not rows:
        return (f"Mesh VPN detect nahi hua. Setup:\n" + "\n".join(guide()["steps"])
                + f"\nLinks: Tailscale {VPN_LINKS['tailscale']} · ZeroTier {VPN_LINKS['zerotier']}")
    us = urls(port)
    return ("Mesh VPN: " + " · ".join(rows)
            + (f" — phone URL: {us[0]['url']}" if us else " — connect/join karne ke baad URL yahan aayega. ")
            + " " + guide()["vpn_only_tip"])
