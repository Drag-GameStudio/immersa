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
        "id": "oracle-free", "target": "oracle", "provider": "Oracle Cloud", "plan": "Always Free VM", "priceUsd": 0,
        "tiers": ["min"],
        "what": "One VM in the user's Oracle account: Immersa creates network + VM, installs Docker, runs the compose, HTTPS via Caddy on <project>.<ip>.sslip.io.",
        "limits": "Ampere A1 total 2 OCPU / 12 GB (halved in 2026) or AMD E2.1.Micro 1 GB; card needed for sign-up only; A1 capacity is sometimes unavailable — Immersa then falls back to E2.1.Micro",
        "oneClick": True,
        "sources": [{"title": "Oracle — Always Free Resources", "url": "https://docs.oracle.com/iaas/Content/FreeTier/resourceref.htm"}],
    },
    {
        "id": "oracle-paid", "target": "oracle", "provider": "Oracle Cloud", "plan": "Ampere A1 VM (Pay As You Go)", "priceUsd": None,
        "tiers": ["mid", "max"],
        "what": "The same verified Oracle pipeline on a bigger A1 VM. Price = (OCPU − free) × OCPU-hour + (GB − free) × GB-hour × 730 h; look up current rates.",
        "limits": "needs the Oracle account upgraded to Pay As You Go; one VM = no automatic failover; resize the VM in the Oracle console, then press Go live again",
        "oneClick": False,
        "sources": [{"title": "Oracle — Arm (Ampere A1) pricing", "url": "https://www.oracle.com/cloud/compute/arm/pricing/"}],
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
    {"provider": "Hetzner / other VPS", "reason": "Would work over SSH like Oracle, but Immersa hasn't been tested on it yet — not offered until it is.",
     "url": "https://www.hetzner.com/cloud/"},
]

VERIFIED_NAMES = {"this pc", "oracle cloud", "oracle", "cloudflare"}


def is_verified(provider: str) -> bool:
    p = (provider or "").strip().lower()
    return any(p.startswith(n) for n in VERIFIED_NAMES)


def public() -> dict:
    return {"checked": CHECKED, "verified": VERIFIED, "excluded": EXCLUDED}


def prompt_block() -> str:
    lines = [f"HOSTING CATALOG (checked {CHECKED}). Host the app ONLY on these — Immersa can launch nothing else:"]
    for v in VERIFIED:
        price = "$0" if v["priceUsd"] == 0 else "look up current rates"
        lines.append(f"- provider \"{v['provider']}\", plan \"{v['plan']}\" — tiers {'/'.join(v['tiers'])}, {price}. {v['what']} Limits: {v['limits']}. Source: {v['sources'][0]['url']}")
    lines.append("Do NOT use for hosting: " + "; ".join(f"{e['provider']} ({e['reason'].split('.')[0]})" for e in EXCLUDED) + ".")
    lines.append("Everything from docker-compose (web, API, DB, cache, queue) runs inside that one host — list each card as a service of that host "
                 "with priceUsd 0 except the VM line itself. Third-party APIs the architecture truly needs (AI model API, email, payments) "
                 "may be listed with provider = the API vendor and \"kind\":\"api\" — they are usage costs, not hosting.")
    return "\n".join(lines)
