"""Domains: the address an app gets on the server. Free choices + the user's own name, or a domain the user owns.

sslip.io / nip.io — any <name>.<server-ip>.sslip.io resolves to that IP with no sign-up (the default of Immersa).
DuckDNS           — <name>.duckdns.org: free account on duckdns.org; Immersa sets the IP with the token.
Own domain        — any name the user owns: an A record to the server's IP; Immersa checks DNS before it switches.
HTTPS certificates come from the shared Caddy on the server (Let's Encrypt) automatically.
"""
from __future__ import annotations

import asyncio
import re
import socket

import httpx

from . import oracle as O

LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$")
HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
PROVIDERS = [
    {"id": "sslip", "title": "sslip.io", "suffix": "sslip.io", "free": True, "signup": False, "text": "Works at once, no account. Your name + the server's IP in the address."},
    {"id": "nip", "title": "nip.io", "suffix": "nip.io", "free": True, "signup": False, "text": "Same idea as sslip.io, another free service — a good second choice."},
    {"id": "duckdns", "title": "DuckDNS", "suffix": "duckdns.org", "free": True, "signup": True,
     "text": "A short address (name.duckdns.org). Needs a free account at duckdns.org: create the name there, then paste your token here."},
    {"id": "own", "title": "My own domain", "suffix": "", "free": False, "signup": False,
     "text": "A domain you already own (app.mysite.com). You add one DNS record, Immersa checks it and switches."},
]


class DomainError(RuntimeError):
    pass


def _ip() -> str:
    ip = O.state().get("ip")
    if not ip:
        raise DomainError("No server is selected — open Servers, make a server active and deploy first.")
    return ip


def host_for(mode: str, name: str) -> str:
    name = (name or "").strip().lower()
    ip = _ip()
    if mode in ("sslip", "nip"):
        if not LABEL.match(name):
            raise DomainError("The name may have letters, digits and dashes only (up to 42 characters).")
        return f"{name}.{ip.replace('.', '-')}.{'sslip.io' if mode == 'sslip' else 'nip.io'}"
    if mode == "duckdns":
        if not LABEL.match(name):
            raise DomainError("The DuckDNS name may have letters, digits and dashes only.")
        return f"{name}.duckdns.org"
    if mode == "own":
        h = re.sub(r"^https?://", "", name).split("/")[0].strip(".")
        if not HOST.match(h):
            raise DomainError("That does not look like a domain name (e.g. app.mysite.com).")
        return h
    raise DomainError("Unknown kind of domain")


async def resolve(host: str) -> list[str]:
    def go() -> list[str]:
        try:
            return sorted(set(socket.gethostbyname_ex(host)[2]))
        except OSError:
            return []
    return await asyncio.to_thread(go)


async def check(mode: str, name: str) -> dict:
    host, ip = host_for(mode, name), _ip()
    got = await resolve(host)
    ok = ip in got
    why = "" if ok else (f"{host} does not point to {ip} yet" + (f" (it points to {', '.join(got)})" if got else " (no DNS record found)") +
                         (". Add an A record for it with the value " + ip + ", wait a few minutes and check again." if mode == "own" else "."))
    return {"host": host, "ip": ip, "resolved": got, "ok": ok, "why": why}


async def duckdns_set(name: str, token: str) -> None:
    ip = _ip()
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False) as c:
            r = await c.get("https://www.duckdns.org/update", params={"domains": name, "token": token, "ip": ip})
    except httpx.HTTPError as e:
        raise DomainError(f"Could not reach duckdns.org: {e.__class__.__name__}")
    if r.text.strip().upper() != "OK":
        raise DomainError("DuckDNS refused the update — check that the name exists in your DuckDNS account and the token is correct.")


async def wait_https(host: str, tries: int = 8) -> tuple[bool, str]:
    last = ""
    for _ in range(tries):
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=True) as c:
                r = await c.get(f"https://{host}/")
            return True, f"HTTPS works (HTTP {r.status_code})"
        except httpx.HTTPError as e:
            last = e.__class__.__name__
        await asyncio.sleep(5)
    return False, f"The address is switched, but HTTPS is not answering yet ({last}). The certificate can take a minute — reload later."


def current(pid: str) -> dict:
    d = (O.state().get("domains") or {}).get(pid) or {}
    return {"host": d.get("host") or "", "mode": d.get("mode") or "", "name": d.get("name") or ""}


def save(pid: str, mode: str, name: str, host: str) -> None:
    ds = dict(O.state().get("domains") or {})
    ds[pid] = {"host": host, "mode": mode, "name": name}
    O.save_state(domains=ds)


def reset(pid: str) -> None:
    ds = dict(O.state().get("domains") or {})
    ds.pop(pid, None)
    O.save_state(domains=ds)
