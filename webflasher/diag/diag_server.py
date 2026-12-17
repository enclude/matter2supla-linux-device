# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Zgłoszenia diagnostyczne strony wgrywania Matter2Supla Linux (przeniesione z usługi strony wersji ESP, ten sam autor
# i licencja). Tylko biblioteka standardowa. Nie zapisuje adresów IP ani nagłówków, tylko treść zgłoszenia.
#   POST /api/diag  (text/plain; zapis konsoli albo diagnostyka pudełka radiowego zanonimizowane w przeglądarce, a docelowo
#                    także dane z panelu bramki) -> {"id": numer zgłoszenia}; treść musi zaczynać się znacznikiem MARKER.
# Ograniczenia: rozmiar zgłoszenia, liczba zgłoszeń na godzinę (łącznie), łączny rozmiar katalogu i czas przechowywania
# (stare zgłoszenia usuwa przy starcie, co DIAG_PRUNE_HOURS godzin i przy każdym nowym zgłoszeniu).
#
# Podgląd konsoli na żywo (strona wgrywania -> strona podglądu): sesje tylko w pamięci, nic nie trafia na dysk.
#   POST /api/live/send  (nagłówek X-Live-Key: klucz nadawcy, treść: kolejny fragment tekstu) -> {"id": identyfikator podglądu}
#   POST /api/live/end   (nagłówek X-Live-Key) -> koniec sesji
#   GET  /api/live/view/<id>?from=<pozycja> -> {"pos", "text", "ended", "skipped"}
# Identyfikator podglądu to skrót klucza nadawcy: kto zna tylko link do podglądu, nie może dopisywać do sesji.
import hashlib
import json
import os
import secrets
import re
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA = os.environ.get("DIAG_DIR", "/data")
MAX_BODY = int(os.environ.get("DIAG_MAX_BODY", str(512 * 1024)))
MAX_PER_HOUR = int(os.environ.get("DIAG_MAX_PER_HOUR", "30"))
MAX_FILES = int(os.environ.get("DIAG_MAX_FILES", "1000"))
MAX_TOTAL = int(os.environ.get("DIAG_MAX_TOTAL_MB", "200")) * 1024 * 1024
KEEP_DAYS = int(os.environ.get("DIAG_KEEP_DAYS", "90"))
PRUNE_HOURS = float(os.environ.get("DIAG_PRUNE_HOURS", "6"))
MARKER = "=== Matter2Supla Linux: dane diagnostyczne ==="

_lock = threading.Lock()
_recent = deque()

LIVE_MAX_SESSIONS = int(os.environ.get("LIVE_MAX_SESSIONS", "5"))
LIVE_NEW_PER_HOUR = int(os.environ.get("LIVE_NEW_PER_HOUR", "20"))
LIVE_MAX_CHUNK = int(os.environ.get("LIVE_MAX_CHUNK", str(64 * 1024)))  # bajty jednego fragmentu
LIVE_MAX_TEXT = int(os.environ.get("LIVE_MAX_TEXT", str(512 * 1024)))  # znaki trzymane w pamięci na sesję (najnowsze)
LIVE_MAX_AGE = int(os.environ.get("LIVE_MAX_AGE_S", str(2 * 3600)))  # najdłuższa sesja
LIVE_IDLE = int(os.environ.get("LIVE_IDLE_S", "600"))  # sesja bez nowych danych (także zakończona) znika po tym czasie
_KEY_RE = re.compile(r"^[0-9a-f]{32,64}$")
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_live_lock = threading.Lock()
_live = {}  # id podglądu -> sesja
_live_new = deque()


class _Live:
    def __init__(self, now):
        self.created = now
        self.touched = now
        self.base = 0  # liczba znaków usuniętych z początku
        self.text = ""
        self.ended = False


def _live_id(key):
    return hashlib.sha256(("m2s-linux-live:" + key).encode()).hexdigest()[:32]


def _live_prune(now):
    for ident in [i for i, s in _live.items() if now - s.touched > LIVE_IDLE or now - s.created > LIVE_MAX_AGE + LIVE_IDLE]:
        del _live[ident]


def _prune():
    """Usuwa zgłoszenia starsze niż KEEP_DAYS (i resztki .tmp); zwraca (liczba plików, łączny rozmiar, usunięte) po usunięciu.
    Wywoływać pod _lock: zapis zgłoszenia (plik .tmp) też trwa pod nim."""
    limit = time.time() - KEEP_DAYS * 86400
    count = total = removed = 0
    for name in os.listdir(DATA):
        path = os.path.join(DATA, name)
        try:
            st = os.stat(path)
        except FileNotFoundError:
            continue
        if name.endswith(".tmp") or st.st_mtime < limit:
            try:
                os.unlink(path)
                removed += 1
            except FileNotFoundError:
                pass
            continue
        count += 1
        total += st.st_size
    return count, total, removed


def _prune_loop():
    """Sprzątanie niezależne od nowych zgłoszeń: przy starcie usługi i potem co PRUNE_HOURS godzin."""
    while True:
        try:
            with _lock:
                count, _, removed = _prune()
            if removed:
                _log("sprzątanie: usunięte pliki starsze niż %d dni: %d, zostało: %d" % (KEEP_DAYS, removed, count))
        except OSError as e:
            _log("sprzątanie zgłoszeń: %s" % e)
        time.sleep(max(PRUNE_HOURS, 0.01) * 3600)


# Identyfikator podglądu na żywo działa jak hasło (kto go zna, widzi konsolę), więc nie trafia do logu usługi.
_LIVE_PATH_RE = re.compile(r"/api/live/view/[^\s\"'?]*(\?[^\s\"']*)?")


def _log(msg):
    sys.stderr.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), _LIVE_PATH_RE.sub("/api/live/view/<id>", msg)))


class Handler(BaseHTTPRequestHandler):
    server_version = "m2s-linux-diag"
    sys_version = ""

    def log_message(self, fmt, *args):  # bez adresu klienta i bez identyfikatora podglądu
        _log(fmt % args)

    def _reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Live-Key")  # X-Live-Key: podgląd z panelu bramki
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if not path.startswith("/api/live/view/"):
            return self._reply(404, {"error": "nie ma takiej strony"})
        ident = path[len("/api/live/view/"):]
        if not _ID_RE.match(ident):
            return self._reply(404, {"error": "nie ma takiego podglądu"})
        start = 0
        for part in query.split("&"):
            if part.startswith("from=") and part[5:].isdigit():
                start = int(part[5:])
        now = time.time()
        with _live_lock:
            _live_prune(now)
            s = _live.get(ident)
            if s is None:
                return self._reply(404, {"error": "nie ma takiego podglądu (zakończony albo wygasł)"})
            end = s.base + len(s.text)
            skipped = start < s.base
            start = min(max(start, s.base), end)
            reply = {"pos": end, "text": s.text[start - s.base:], "ended": s.ended, "skipped": skipped}
        self._reply(200, reply)

    def _live_post(self, path):
        key = self.headers.get("X-Live-Key", "")
        if not _KEY_RE.match(key):
            return self._reply(400, {"error": "brak klucza sesji"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._reply(411, {"error": "brak długości"})
        if length < 0 or length > LIVE_MAX_CHUNK:
            return self._reply(413, {"error": "fragment jest za duży"})
        raw = self.rfile.read(length) if length else b""
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return self._reply(400, {"error": "fragment nie jest tekstem UTF-8"})
        ident = _live_id(key)
        now = time.time()
        with _live_lock:
            _live_prune(now)
            s = _live.get(ident)
            if path == "/api/live/end":
                if s is not None:
                    s.ended = True
                    s.touched = now
                return self._reply(200, {"id": ident})
            if s is None:
                while _live_new and now - _live_new[0] > 3600:
                    _live_new.popleft()
                if len(_live) >= LIVE_MAX_SESSIONS or len(_live_new) >= LIVE_NEW_PER_HOUR:
                    return self._reply(503, {"error": "za dużo podglądów naraz, spróbuj później"})
                _live_new.append(now)
                s = _live[ident] = _Live(now)
                self.log_message("podgląd na żywo: nowa sesja (razem %d)", len(_live))
            if s.ended or now - s.created > LIVE_MAX_AGE:
                s.ended = True
                return self._reply(410, {"error": "podgląd zakończony (limit czasu)"})
            s.touched = now
            s.text += text
            over = len(s.text) - LIVE_MAX_TEXT
            if over > 0:
                cut = s.text.find("\n", over)
                cut = over if cut < 0 else cut + 1
                s.text = s.text[cut:]
                s.base += cut
        self._reply(200, {"id": ident})

    def do_POST(self):
        path = self.path.split("?")[0]
        if path in ("/api/live/send", "/api/live/end"):
            return self._live_post(path)
        if path != "/api/diag":
            return self._reply(404, {"error": "nie ma takiej strony"})
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._reply(411, {"error": "brak długości zgłoszenia"})
        if length <= 0 or length > MAX_BODY:
            return self._reply(413, {"error": "zgłoszenie jest za duże (limit %d KB)" % (MAX_BODY // 1024)})
        raw = self.rfile.read(length)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return self._reply(400, {"error": "zgłoszenie nie jest tekstem UTF-8"})
        if MARKER not in text[:4096]:
            return self._reply(400, {"error": "to nie są dane diagnostyczne Matter2Supla Linux"})
        now = time.time()
        with _lock:
            while _recent and now - _recent[0] > 3600:
                _recent.popleft()
            if len(_recent) >= MAX_PER_HOUR:
                return self._reply(429, {"error": "za dużo zgłoszeń, spróbuj za godzinę"})
            count, total, _ = _prune()
            if count >= MAX_FILES or total + length > MAX_TOTAL:
                return self._reply(507, {"error": "brak miejsca na zgłoszenia, spróbuj później"})
            _recent.append(now)
            ident = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)) + "-" + secrets.token_hex(3)
            path = os.path.join(DATA, ident + ".txt")
            fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)  # czytelne dla nginx (podgląd w sieci lokalnej)
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.replace(path + ".tmp", path)
        self.log_message("zgłoszenie %s, %d B", ident, length)
        self._reply(201, {"id": ident})


def main():
    os.makedirs(DATA, exist_ok=True)
    port = int(os.environ.get("DIAG_PORT", "8000"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.daemon_threads = True
    sys.stderr.write("m2s-linux-diag: port %d, katalog %s\n" % (port, DATA))
    threading.Thread(target=_prune_loop, name="prune", daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
