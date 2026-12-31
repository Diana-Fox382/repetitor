"""Настоящий Репетитор, которому проверка может давать команды: выражение на Python приходит по HTTP и считается рядом с ним."""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
root, port = sys.argv[1], int(sys.argv[2])
os.chdir(root); sys.path.insert(0, root); sys.argv[:] = [os.path.join(root, "tutor.py")]
import overlay
if os.environ.get("OLD_WINDOWS"):          # как на Windows 10 у Дианы: окно пометок попадает в снимки экрана
    overlay.user32.SetWindowDisplayAffinity = lambda *a: 0
import tutor
if tutor.IMPORT_ERROR:
    print(tutor.IMPORT_ERROR, flush=True); sys.exit(1)
HOLD = {}
first = tutor.Api.__init__


def init(self, *a, **k):
    first(self, *a, **k)
    HOLD["api"] = self


tutor.Api.__init__ = init


class Ask(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        code = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        try:
            out = eval(code, {"api": HOLD.get("api"), "tutor": tutor, "os": os, "sys": sys, "threading": threading, "json": json})
        except Exception as e:
            out = f"!{type(e).__name__}: {e}"
        data = json.dumps(out, default=str).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", port), Ask).serve_forever, daemon=True).start()
tutor.main()
