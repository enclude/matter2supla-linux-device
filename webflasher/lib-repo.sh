# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Wspólne dla auto-update.sh, update-edge.sh i update-page.sh (dołączane przez `source`): klon publicznego
# repozytorium bez plików (git clone --bare --filter=blob:none, tylko HTTPS, bez kluczy i tokenów) w EDGE_SRC
# (domyślnie ../edge-src obok katalogu webflasher/), pobieranie gałęzi, ostatni commit zmieniający podane
# ścieżki, porównanie wdrożonej kopii automatu z repozytorium i plik stanu dla strony /dev. Z repozytorium
# nic nie jest tu uruchamiane: kod z niego trafia tylko do budowy w kontenerze (build-all.sh, docker compose
# build), a polecenia na serwerze pochodzą z wdrożonej kopii.

REPO="${M2S_REPO:-enclude/matter2supla-linux-device}"
BRANCH="${M2S_EDGE_BRANCH:-main}"
SRC="${EDGE_SRC:-$HERE/../edge-src}"
STATE="$HERE/state"
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "nieprawidłowe M2S_REPO" >&2; exit 1; }
[[ "$BRANCH" =~ ^[A-Za-z0-9_./-]+$ ]] || { echo "nieprawidłowe M2S_EDGE_BRANCH" >&2; exit 1; }
URL="https://github.com/$REPO.git"
mkdir -p "$STATE"

g() { git -C "$SRC" -c protocol.allow=never -c protocol.https.allow=always -c core.hooksPath=/dev/null "$@"; }

# Klon przy pierwszym uruchomieniu, potem pobranie gałęzi. Odmowa pracy, gdy klon wskazuje inne repozytorium.
sync_repo() {
  if [ ! -f "$SRC/HEAD" ]; then
    git -c protocol.allow=never -c protocol.https.allow=always clone --quiet --bare --filter=blob:none \
      --branch "$BRANCH" "$URL" "$SRC"
  fi
  local have
  have="$(g config --get remote.origin.url || true)"
  [ "$have" = "$URL" ] || { echo "$(date -Is) klon $SRC wskazuje $have zamiast $URL - przerwano" >&2; exit 1; }
  g fetch --quiet --force --tags origin "+refs/heads/$BRANCH:refs/heads/$BRANCH"
}

# Ostatni commit gałęzi zmieniający którąkolwiek z podanych ścieżek (pełny skrót).
last_commit() {
  local c
  c="$(g log -1 --format=%H "refs/heads/$BRANCH" -- "$@")"
  [[ "$c" =~ ^[0-9a-f]{40}$ ]] || { echo "$(date -Is) nie znaleziono commitu dla: $*" >&2; exit 1; }
  echo "$c"
}

state_get() { cat "$STATE/$1" 2>/dev/null || true; }
state_set() { printf '%s\n' "$2" > "$STATE/$1.new" && mv -f "$STATE/$1.new" "$STATE/$1"; }
state_del() { local n; for n in "$@"; do rm -f "$STATE/$n"; done; }
now_utc() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# Pliki automatu (względem webflasher/), które działają na serwerze z wdrożonej kopii. Ich zmiany w repozytorium
# nigdy nie wdrażają się same: update-page.sh codziennie przypomina o nich w dzienniku, a strona /dev pokazuje je
# z firmware/automat.json (write_status).
HOST_FILES=(docker-compose.yml auto-update.sh update-page.sh update-edge.sh lib-repo.sh fetch-release.sh
            build-all.sh firmware_tool.py)

# Odcisk wdrożonej kopii automatu - zmienia się po każdym ręcznym wdrożeniu, które coś zmieniło. Część znacznika
# nieudanej budowy: ten sam commit jest budowany ponownie dopiero po zmianie automatu (albo z --force).
automat_id() {
  local f
  for f in "${HOST_FILES[@]}"; do
    printf '%s ' "$f"
    if [ -f "$HERE/$f" ]; then sha256sum < "$HERE/$f"; else echo brak; fi
  done | sha256sum | cut -c1-16
}

# Pliki automatu różne od tych w gałęzi (identyfikatory blobów: klon bez plików ma drzewa, więc nic nie pobiera,
# a wdrożona kopia z pack.sh ma te same bajty co repozytorium). Plik usunięty z repozytorium jest pomijany.
host_outdated() {
  local f want have
  for f in "${HOST_FILES[@]}"; do
    want="$(g rev-parse --verify -q "refs/heads/$BRANCH:webflasher/$f" 2>/dev/null || true)"
    [ -n "$want" ] || continue
    have="$(git hash-object --no-filters "$HERE/$f" 2>/dev/null || true)"
    [ "$want" = "$have" ] || printf '%s\n' "$f"
  done
  return 0
}

# Stan automatu dla strony /dev: <katalog firmware>/automat.json (publiczny, nginx podaje go jak pliki firmware).
# Tylko stałe nazwy plików automatu, skróty commitów i czasy - każda wartość ze stanu sprawdzana wzorcem.
write_status() {
  local root="${FIRMWARE_DIR:-$HERE/firmware}"
  mkdir -p "$root"
  python3 -I - "$STATE" "$root/automat.json" "$(automat_id)" "$(now_utc)" <<'PY' || echo "$(date -Is) nie zapisano automat.json" >&2
import json, os, re, sys
state, out, aid, now = sys.argv[1:5]
COMMIT = re.compile(r"^[0-9a-f]{40}$")
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
NAME = re.compile(r"^[a-z_-]+\.(sh|py|yml)$")
def get(name):
    try:
        with open(os.path.join(state, name), encoding="utf-8") as f:
            return f.read(4096).strip()
    except OSError:
        return ""
def t(v):
    return v if TIME.match(v) else None
outdated = [n for n in get("host-outdated").split() if NAME.match(n)]
failed = None
parts = get("edge-failed").split()
if parts and COMMIT.match(parts[0]):
    stage = get("edge-failed-stage")
    failed = {"commit": parts[0], "stage": stage if stage in ("budowa", "sprawdzenie") else None,
              "at": t(get("edge-failed-at"))}
building = None
parts = get("edge-building").split()
if len(parts) == 2 and COMMIT.match(parts[0]):
    building = {"commit": parts[0], "since": t(parts[1])}
doc = {"checked": now, "automat": aid if re.match(r"^[0-9a-f]{16}$", aid) else None,
       "outdated": outdated, "outdated_since": t(get("host-pending-since")) if outdated else None,
       "edge_failed": failed, "edge_building": building}
tmp = out + ".new"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=1)
    f.write("\n")
os.chmod(tmp, 0o644)
os.replace(tmp, out)
PY
}
