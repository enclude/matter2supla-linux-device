# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Wspólne dla update-edge.sh i update-page.sh (dołączane przez `source`): klon publicznego repozytorium
# bez plików (git clone --bare --filter=blob:none, tylko HTTPS, bez kluczy i tokenów) w EDGE_SRC
# (domyślnie ../edge-src obok katalogu webflasher/), pobieranie gałęzi i ostatni commit zmieniający
# podane ścieżki. Z repozytorium nic nie jest tu uruchamiane: kod z niego trafia tylko do budowy
# w kontenerze (build-all.sh, docker compose build), a polecenia na serwerze pochodzą z wdrożonej kopii.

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
