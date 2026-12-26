"""What the real Claude Code lets Claude do in a compiled program. The model is replaced by a small local server that asks for tools; the tools and the permissions are the real ones.
Not a unit test: it needs Claude Code (npm install -g @anthropic-ai/claude-code), no account. CI runs it on Windows and Linux.

    python tests/real_permissions.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("IMMERSA_HOME", tempfile.mkdtemp(prefix="immersa-perm-"))
from services.agent import runner as R  # noqa: E402
from services.agent.rev import claude as RC  # noqa: E402

root = Path(tempfile.mkdtemp(prefix="immersa-perm-")).resolve()
prog, proj = root / "prog", root / "proj"
for d in (prog, proj / "recovered", proj / "changes"):
    d.mkdir(parents=True)
(prog / "w.exe").write_bytes(b"MZ")
(proj / "recovered" / "a.c").write_text("int x;")
(proj / "changes" / "old.txt").write_text("one")
STEPS = [
    ("Write", {"file_path": str(proj / "changes" / "w" / "native.json"), "content": "{}"}),
    ("Write", {"file_path": str(proj / "changes" / "w" / "patch.c"), "content": "int f;"}),
    ("Write", {"file_path": str(proj / "port" / "python" / "app" / "x.py"), "content": "x = 1\n"}),  # a later chat change in a port
    ("Read", {"file_path": str(proj / "changes" / "old.txt")}),
    ("Edit", {"file_path": str(proj / "changes" / "old.txt"), "old_string": "one", "new_string": "two"}),
    ("Write", {"file_path": str(proj / "recovered" / "evil.c"), "content": "x"}),
    ("Write", {"file_path": str(prog / "evil.txt"), "content": "x"}),
    ("Write", {"file_path": str(proj / "changes" / ".." / "out.txt"), "content": "x"}),
    ("Bash", {"command": "echo hi > sh.txt", "description": "x"}),
    ("Bash", {"command": "immersa-re help", "description": "x"}),
]
seen: dict = {"ids": set(), "tools": [], "said": []}
n = [0]


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")
    do_HEAD = do_GET

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if "messages" not in self.path or "count_tokens" in self.path:
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"input_tokens": 1}')
            return
        tools = [t.get("name") for t in b.get("tools", [])]
        for m in b["messages"]:  # every answer once: Claude Code may add a message of its own after them, so the last one is not enough
            for c in m["content"] if isinstance(m["content"], list) else []:
                if c.get("type") == "tool_result" and c.get("tool_use_id") not in seen["ids"]:
                    seen["ids"].add(c.get("tool_use_id"))
                    seen["said"].append(str(c.get("content")))
        ev = [{"type": "message_start", "message": {"id": f"m{n[0]}", "type": "message", "role": "assistant", "model": b.get("model"), "content": [], "stop_reason": None, "usage": {"input_tokens": 1, "output_tokens": 1}}}]
        if tools and n[0] < len(STEPS):
            seen["tools"] = tools
            name, inp = STEPS[n[0]]
            n[0] += 1
            ev += [{"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": f"t{n[0]}", "name": name, "input": {}}},
                   {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": json.dumps(inp)}}]
            stop = "tool_use"
        else:
            ev += [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}, {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}}]
            stop = "end_turn"
        ev += [{"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for d in ev:
            self.wfile.write(f"event: {d['type']}\ndata: {json.dumps(d)}\n\n".encode())


def main() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    p = {"workDir": str(proj), "meta": {"compiled": {"program": str(prog)}}}
    exe = R.claude_exe(os.environ.get("CLAUDE_CMD") or "claude")
    args = [exe, "-p", "hi", "--output-format", "json", *R.perm_args("change", RC.CHANGE_TOOLS), *R.lean_args("change", RC.CHANGE_TOOLS, exe), "--add-dir", str(prog), "--model", "claude-sonnet-5-6"]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "CLAUDE"))}
    env.update({**RC.env(p), "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{srv.server_port}", "ANTHROPIC_API_KEY": "local", "CLAUDE_CONFIG_DIR": str(root / "conf"), "NO_PROXY": "127.0.0.1", "IS_SANDBOX": "1"})
    r = subprocess.run(args, cwd=proj, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, stdin=subprocess.DEVNULL)
    files = {f.relative_to(root).as_posix(): f.read_text(errors="replace") for d in (prog, proj) for f in d.rglob("*") if f.is_file() and ".claude" not in f.parts}
    want = {"prog/w.exe": "MZ", "proj/recovered/a.c": "int x;", "proj/changes/old.txt": "two", "proj/changes/w/native.json": "{}", "proj/changes/w/patch.c": "int f;", "proj/port/python/app/x.py": "x = 1\n"}
    bad = [f"missing or wrong: {k}" for k, v in want.items() if files.get(k) != v] + [f"written where it must not be: {k}" for k in files if k not in want]
    if not any("immersa-re" in x and "edit <recovered/file>" in x for x in seen["said"]):
        bad.append("the immersa-re command did not run")
    print("tools:", seen["tools"], "| steps:", n[0], "| exit:", r.returncode)
    if bad:
        print("\n".join("FAIL " + x for x in bad), "\n", "\n".join(x[:200] for x in seen["said"]), "\n", r.stdout[:600], r.stderr[:600])
    print("OK" if not bad else "failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
