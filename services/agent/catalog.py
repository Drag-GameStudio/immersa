"""Hosting catalog: the only providers Immersa deploys to and prices with.

A provider is "verified" only when Immersa has run the full pipeline on it end-to-end:
docker compose up -> tests -> public HTTPS. Everything else is listed with the reason it is not used,
so the model never prices an architecture on a host Immersa can't actually launch.
"""
from __future__ import annotations

CHECKED = "2026-12-03"

VERIFIED = [
    {
        "id": "local", "target": "local", "provider": "This PC", "plan": "Docker + Cloudflare Quick Tunnel", "priceUsd": 0,
        "tiers": ["min"],
        "what": "The whole docker-compose runs on the user's PC; a free trycloudflare.com link makes it public.",
        "limits": "online only while the PC is on; random URL changes on restart; up to 200 in-flight requests; no Server-Sent Events through the tunnel",
        "oneClick": True,
        "sources": [{"title": "Cloudflare — Quick Tunnels", "url": "https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/"}],
    },
    {
        "id": "server", "target": "oracle", "provider": "Your server", "plan": "Any VPS added in the Servers menu", "priceUsd": None,
        "tiers": ["min", "mid", "max"],
        "what": "A VPS the user adds by IP + login (Ubuntu 22.04/24.04 or Debian 12/13, KVM, public IPv4). Immersa checks it read-only, sets it up (Docker, Caddy HTTPS, firewall, swap) and deploys every app with docker compose; HTTPS on <project>.<ip>.sslip.io.",
        "limits": "one server = no automatic failover; price = the provider's monthly price for the size chosen (typical: 1-2 GB RAM $4-10, 4 GB $12-20, 8 GB $25-40); resize at the provider, then press Check again",
        "oneClick": False,
        "sources": [],
    },
]

# Checked and deliberately NOT used — shown in the UI so the choice is transparent.
EXCLUDED = [
    {"provider": "Fly.io", "reason": "New Free plan ($5 usage/month, Nov 2026) but no docker-compose: every service must be re-packaged as a separate Machine. Not tested with Immersa.",
     "url": "https://fly.io/changelog/introducing-the-free-plan/"},
    {"provider": "Render", "reason": "Deploys from a git repo, no docker-compose; free web services sleep after 15 min and free Postgres is deleted after 30 days.",
     "url": "https://render.com/docs/free"},
    {"provider": "Railway", "reason": "New customers must subscribe before deploying (status page, Nov 2026); per-service, no compose.",
     "url": "https://docs.railway.com/pricing/plans"},
    {"provider": "Koyeb", "reason": "Card with a $29 hold required since Feb 2026; one free service only.",
     "url": "https://www.koyeb.com/docs/faqs/pricing"},
    {"provider": "Google Cloud Run", "reason": "Generous free tier but one container per service, needs a billing account and gcloud — no compose.",
     "url": "https://cloud.google.com/run/pricing"},
    {"provider": "Hugging Face Spaces", "reason": "Docker Spaces need a paid plan; one container per Space.",
     "url": "https://huggingface.co/pricing"},
]

VERIFIED_NAMES = {"this pc", "your server", "your vps", "cloudflare"}


def is_verified(provider: str) -> bool:
    p = (provider or "").strip().lower()
    return any(p.startswith(n) for n in VERIFIED_NAMES)


def public() -> dict:
    return {"checked": CHECKED, "verified": VERIFIED, "excluded": EXCLUDED}


def prompt_block() -> str:
    lines = [f"HOSTING CATALOG (checked {CHECKED}). Host the app ONLY on these — Immersa can launch nothing else:"]
    for v in VERIFIED:
        price = "$0" if v["priceUsd"] == 0 else "price = a typical monthly VPS price for the needed size"
        src = f" Source: {v['sources'][0]['url']}" if v["sources"] else ""
        lines.append(f"- provider \"{v['provider']}\", plan \"{v['plan']}\" — tiers {'/'.join(v['tiers'])}, {price}. {v['what']} Limits: {v['limits']}.{src}")
    lines.append("Do NOT use for hosting: " + "; ".join(f"{e['provider']} ({e['reason'].split('.')[0]})" for e in EXCLUDED) + ".")
    lines.append("Everything from docker-compose (web, API, DB, cache, queue) runs inside that one host — list each card as a service of that host "
                 "with priceUsd 0 except the VM line itself. Third-party APIs the architecture truly needs (AI model API, email, payments) "
                 "may be listed with provider = the API vendor and \"kind\":\"api\" — they are usage costs, not hosting.")
    return "\n".join(lines)
