# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Test usługi zgłoszeń (diag/diag_server.py): CORS dla nadawcy podglądu na żywo z innego pochodzenia (strona /dev
panelu bramki), sesja send -> view -> end, limity i zgłoszenie. Sama biblioteka standardowa, usługa w tym procesie.
Uruchomienie: python3 webflasher/test/diag-test.py"""
import importlib.util
import json
import os
import secrets
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["DIAG_DIR"] = tempfile.mkdtemp(prefix="m2s-diag-test-")
spec = importlib.util.spec_from_file_location("diag_server", os.path.join(HERE, "..", "diag", "diag_server.py"))
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)
diag._log = lambda *a: None

srv = ThreadingHTTPServer(("127.0.0.1", 0), diag.Handler)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
ORIGIN = "https://192.0.2.10:8099"
n = 0


def call(method, path, body=None, headers=None):
    req = urllib.request.Request(BASE + path, data=body, method=method, headers=dict(headers or {}, Origin=ORIGIN))
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def t(name, fn):
    global n
    fn()
    n += 1
    print("ok - " + name)


def preflight():
    for path in ("/api/live/send", "/api/live/end", "/api/diag"):
        st, h, _ = call("OPTIONS", path, headers={"Access-Control-Request-Method": "POST",
                                                  "Access-Control-Request-Headers": "content-type,x-live-key"})
        assert st == 204, (path, st)
        assert h["Access-Control-Allow-Origin"] == "*"
        allowed = {x.strip().lower() for x in h["Access-Control-Allow-Headers"].split(",")}
        assert {"content-type", "x-live-key"} <= allowed, allowed
        assert "POST" in h["Access-Control-Allow-Methods"]
        assert h.get("Access-Control-Allow-Credentials") is None   # bez ciasteczek: `*` nie może iść z credentials


KEY = secrets.token_hex(32)


def live_session():
    st, h, body = call("POST", "/api/live/send", "pierwszy wiersz\n".encode(), {"X-Live-Key": KEY, "Content-Type": "text/plain"})
    assert st == 200 and h["Access-Control-Allow-Origin"] == "*", st
    ident = json.loads(body)["id"]
    assert ident == diag._live_id(KEY) and KEY not in ident
    call("POST", "/api/live/send", "drugi wiersz\n".encode(), {"X-Live-Key": KEY})
    st, _, body = call("GET", "/api/live/view/" + ident)
    view = json.loads(body)
    assert st == 200 and view["text"] == "pierwszy wiersz\ndrugi wiersz\n" and not view["ended"]
    st, _, body = call("GET", "/api/live/view/%s?from=%d" % (ident, len("pierwszy wiersz\n")))
    assert json.loads(body)["text"] == "drugi wiersz\n"
    st, _, _ = call("POST", "/api/live/end", b"", {"X-Live-Key": KEY})
    assert st == 200
    st, _, body = call("GET", "/api/live/view/" + ident)
    assert json.loads(body)["ended"] is True
    # po zakończeniu nie da się dopisać
    st, _, _ = call("POST", "/api/live/send", b"jeszcze\n", {"X-Live-Key": KEY})
    assert st == 410, st


def live_limits():
    st, _, _ = call("POST", "/api/live/send", b"x", {})
    assert st == 400                                         # bez klucza
    st, _, _ = call("POST", "/api/live/send", b"x" * (diag.LIVE_MAX_CHUNK + 1), {"X-Live-Key": secrets.token_hex(32)})
    assert st == 413
    st, _, _ = call("GET", "/api/live/view/" + "0" * 32)
    assert st == 404


def report():
    st, h, body = call("POST", "/api/diag", (diag.MARKER + "\ntest\n").encode(), {"Content-Type": "text/plain; charset=utf-8"})
    assert st == 201 and h["Access-Control-Allow-Origin"] == "*"
    ident = json.loads(body)["id"]
    assert os.path.exists(os.path.join(os.environ["DIAG_DIR"], ident + ".txt"))
    st, _, _ = call("POST", "/api/diag", b"bez znacznika", {"Content-Type": "text/plain"})
    assert st == 400


t("preflight: X-Live-Key dozwolony, CORS *, bez credentials", preflight)
t("podgląd na żywo: send -> view -> end, potem 410", live_session)
t("podgląd na żywo: klucz, rozmiar fragmentu, nieznany podgląd", live_limits)
t("zgłoszenie ze znacznikiem przyjęte, bez znacznika odrzucone", report)
srv.shutdown()
print("%d testów przeszło" % n)
sys.exit(0)
