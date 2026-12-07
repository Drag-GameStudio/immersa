"""Immersa as a normal desktop program: no console window, the app opens in its own window (WebView2 through pywebview).

Immersa.exe (windowed) -> this module. Immersa-cli.exe (same files, with a console) keeps the old behaviour: server in a console.
The window shows a short splash, starts the services in the background, loads the app when it answers, and stops everything on close.
"""
from __future__ import annotations

import html
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

SPLASH = """<!doctype html><meta charset=utf-8><title>Immersa</title>
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#0d1117;color:#c9d1d9;font:15px Segoe UI,system-ui,sans-serif">
<div style="text-align:center"><svg width=88 height=88 viewBox="0 0 64 64"><rect width=64 height=64 rx=15 fill="#161b22"/>
<path d="M21 13H15V51H21" fill=none stroke="#8b7bff" stroke-width=4.5 stroke-linecap=round stroke-linejoin=round />
<path d="M43 13H49V51H43" fill=none stroke="#8b7bff" stroke-width=4.5 stroke-linecap=round stroke-linejoin=round />
<circle cx=32 cy=20 r=4.2 fill="#fff"/><rect x=28 y=28 width=8 height=22 rx=4 fill="#fff"/></svg>
<div style="margin-top:18px;font-size:20px;font-weight:600;color:#fff">Immersa</div>
<div id=t style="margin-top:6px;color:#8b949e">Getting ready…</div>
<div style="margin:18px auto 0;width:300px;height:3px;border-radius:3px;background:#21262d;overflow:hidden"><i id=bar style="display:block;width:6%;height:100%;background:#8b7bff;transition:width .4s"></i></div>
<div id=l style="margin:18px auto 0;width:340px;text-align:left;font-size:13px;line-height:1.9"></div></div>
<script>
const ICON={waiting:"○",starting:"◔",ready:"✓",failed:"✗"},COL={waiting:"#484f58",starting:"#8b7bff",ready:"#3fb950",failed:"#ff7b72"};
function esc(s){return String(s).replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]))}
function setStatus(o){
  document.getElementById("t").textContent=o.title;
  document.getElementById("bar").style.width=Math.max(6,Math.round(100*o.done/o.total))+"%";
  document.getElementById("l").innerHTML=o.items.map(i=>"<div style='color:"+COL[i.state]+"'><b style='display:inline-block;width:18px'>"+ICON[i.state]+"</b>"+esc(i.label)
    +(i.state==="starting"&&i.last?"<div style='color:#6e7681;font-size:11.5px;margin-left:18px;line-height:1.3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis'>"+esc(i.last)+"</div>":"")
    +(i.state==="failed"?"<span style='color:#8b949e'> — not responding, see logs/services.log</span>":"")+"</div>").join("");
}
</script>"""


def _fix_std() -> None:
    """A windowed exe has no stdout/stderr: send them to a log file so nothing crashes on print()."""
    from shared.config import LOGS
    LOGS.mkdir(parents=True, exist_ok=True)
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, open(LOGS / "gui.log", "a", encoding="utf-8", buffering=1))


def _up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=2):
            return True
    except Exception:  # noqa: BLE001
        return False


def _error_page(port: int) -> str:
    from shared.config import LOGS
    try:
        tail = "\n".join((LOGS / "services.log").read_text(encoding="utf-8", errors="replace").splitlines()[-14:])
    except OSError:
        tail = ""
    return ("<!doctype html><meta charset=utf-8><body style='margin:0;padding:34px;background:#0d1117;color:#c9d1d9;font:14px Segoe UI,sans-serif'>"
            "<h2 style='color:#fff'>Immersa could not start</h2><p>Something else may be using its ports (an older Immersa window, for example). "
            f"Close it and open Immersa again. The app should answer on port {port}.</p>"
            f"<pre style='background:#161b22;padding:14px;border-radius:10px;white-space:pre-wrap'>{html.escape(tail)}</pre>")


def _edge() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.exists(p):
                return p
    return None


def _fallback_window(url: str, port: int, backend: threading.Thread | None) -> None:
    """No pywebview / WebView2: use Edge in app mode (its own window, no tabs), or tell the user how to stop Immersa."""
    from shared.config import ROOT
    for _ in range(300):
        if _up(port) or (backend and not backend.is_alive()):
            break
        time.sleep(0.4)
    edge = _edge()
    if edge:
        subprocess.run([edge, f"--app={url}", f"--user-data-dir={ROOT / 'edge-profile'}", "--no-first-run", "--window-size=1400,880"], check=False)
        return
    import webbrowser
    webbrowser.open(url)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "Immersa is running in your browser.\nClick OK to stop it.", "Immersa", 0x40)
    except Exception:  # noqa: BLE001
        while True:
            time.sleep(3600)


def main() -> None:
    _fix_std()
    from shared.config import PORTS, ROOT
    import launcher
    port = PORTS["gateway"]
    url = f"http://127.0.0.1:{port}/pc"
    backend = None
    if not _up(port):  # already running (older window or another Immersa window): just open a window on it
        backend = threading.Thread(target=launcher.main, name="immersa-backend", daemon=True)
        backend.start()
    try:
        import webview
    except Exception:  # noqa: BLE001
        _fallback_window(url, port, backend)
    else:
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        except Exception:  # noqa: BLE001
            pass
        window = webview.create_window("Immersa", html=SPLASH, width=1400, height=880, min_size=(1000, 640), background_color="#0d1117")

        def show(win, title: str) -> None:
            """Tell the splash which services are loading and what they are doing right now."""
            try:
                s = launcher.snapshot()
                win.evaluate_js("setStatus(" + json.dumps({**s, "title": title}) + ")")
            except Exception:  # noqa: BLE001 - the splash is not ready yet (or already replaced): nothing to show
                pass

        def boot(win) -> None:
            end = time.time() + 360
            while time.time() < end:
                # a window that started the services waits until every one of them was checked (and Docker is up); one that joined a running Immersa just opens
                if _up(port) and (backend is None or launcher.READY.is_set()):
                    show(win, "Opening the app…")
                    win.load_url(url)
                    return
                s = launcher.snapshot()
                show(win, f"Starting services ({s['done']} of {s['total']})…" if backend is not None else "Connecting to Immersa…")
                if backend is not None and not backend.is_alive():
                    break
                time.sleep(0.4)
            win.load_html(_error_page(port))

        try:
            # private_mode=False: keep localStorage / cookies between launches (the app remembers settings there)
            webview.start(boot, window, private_mode=False, storage_path=str(ROOT / "webview"))
        except Exception:  # noqa: BLE001 - WebView2 runtime missing or failed: Edge app mode
            _fallback_window(url, port, backend)
    # window closed: stop the services this window started
    if backend is not None:
        launcher.STOP.set()
        backend.join(25)
    try:
        launcher.drain()
    finally:
        os._exit(0)


if __name__ == "__main__":
    main()
