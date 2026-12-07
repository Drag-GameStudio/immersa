"""immersa-devops — the command Claude uses: sends one operation to the local Immersa agent and prints the answer."""
import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    pid = os.environ.get("IMMERSA_PID")
    if not pid:
        print("immersa-devops: only runs from Immersa (no IMMERSA_PID)")
        return 2
    url = os.environ.get("IMMERSA_AGENT", "http://127.0.0.1:8102") + f"/devops/{pid}/run"
    args, target = sys.argv[1:], os.environ.get("IMMERSA_TARGET", "local")
    if args and args[0] in ("--local", "--server"):  # pick the machine: this PC or the server (default: the one Immersa set)
        target, args = ("local" if args[0] == "--local" else "oracle"), args[1:]
    body = json.dumps({"target": target, "args": args}).encode()
    req = urllib.request.Request(url, data=body, headers={"content-type": "application/json",
                                                          "x-internal-token": os.environ.get("IMMERSA_INTERNAL_TOKEN", "")})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # localhost — без прокси
    try:
        with opener.open(req, timeout=3600) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"immersa-devops: agent error {e.code}: {e.read().decode('utf-8', 'replace')[:2000]}")
        return 2
    except OSError as e:
        print(f"immersa-devops: agent unavailable: {e}")
        return 2
    sys.stdout.buffer.write((res.get("text") or "").encode("utf-8") + b"\n")
    return int(res.get("code") or 0)


if __name__ == "__main__":
    sys.exit(main())
