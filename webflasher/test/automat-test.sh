#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Automat strony wgrywania (update-edge.sh, lib-repo.sh) na lokalnym repozytorium, bez sieci i bez Dockera:
#  - nieudane sprawdzenie zestawu nie jest ponawiane dla tego samego commitu w każdym cyklu,
#  - ponawia się po zmianie wdrożonej kopii automatu i po nowym commicie firmware,
#  - host_outdated wskazuje pliki automatu różne od gałęzi, a automat.json je opisuje.
# build-all.sh i firmware_tool.py są zastąpione atrapami, `git fetch` atrapą w PATH (klon już jest).
# Użycie: bash webflasher/test/automat-test.sh
set -euo pipefail
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
REAL_GIT="$(command -v git)"
fail() { echo "BŁĄD: $*" >&2; exit 1; }

# git: `fetch` nic nie robi (klon testowy już ma gałąź), reszta bez zmian.
mkdir -p "$T/bin"
cat > "$T/bin/git" <<EOF
#!/bin/bash
for a in "\$@"; do [ "\$a" = fetch ] && exit 0; done
exec "$REAL_GIT" "\$@"
EOF
chmod +x "$T/bin/git"
export PATH="$T/bin:$PATH"
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t

# Repozytorium: radio-firmware/ i webflasher/ z bieżącymi plikami automatu.
W="$T/work"
mkdir -p "$W/radio-firmware" "$W/webflasher"
git -C "$W" init -q -b main
echo v1 > "$W/radio-firmware/x.c"
cp "$SRC_DIR"/{docker-compose.yml,auto-update.sh,update-page.sh,update-edge.sh,lib-repo.sh,fetch-release.sh,build-all.sh,firmware_tool.py} "$W/webflasher/"
git -C "$W" add -A && git -C "$W" commit -qm init
"$REAL_GIT" clone -q --bare "$W" "$T/edge-src"
git -C "$T/edge-src" config remote.origin.url https://github.com/enclude/matter2supla-linux-device.git
push() { git -C "$W" push -q "$T/edge-src" main:main; }

# Wdrożona kopia: prawdziwe update-edge.sh i lib-repo.sh, atrapy budowy i narzędzia.
H="$T/host/webflasher"
mkdir -p "$H"
cp "$W/webflasher/"* "$H/"
cat > "$H/build-all.sh" <<'EOF'
#!/bin/bash
echo x >> "$COUNT"
mkdir -p "$2" && echo obraz > "$2/a.bin"
EOF
cat > "$H/firmware_tool.py" <<'EOF'
import sys
# atrapa: `install` odrzuca zestaw jak stara kopia narzędzia, która nie zna nowego rodzaju firmware
sys.exit(1 if "install" in sys.argv else 0)
EOF
export COUNT="$T/count" EDGE_SRC="$T/edge-src" FIRMWARE_DIR="$T/fw"
: > "$COUNT"
builds() { wc -l < "$COUNT" | tr -d ' '; }
run() { bash "$H/update-edge.sh" "$@" > "$T/out" 2>&1; }

run && fail "nieudane sprawdzenie powinno dać kod błędu"
[ "$(builds)" = 1 ] || fail "pierwsza budowa: $(builds)"
grep -q "odrzucił" "$T/out" || fail "brak komunikatu o odrzuceniu: $(cat "$T/out")"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["edge_failed"]["stage"]=="sprawdzenie", d; assert d["edge_building"] is None, d' "$T/fw/automat.json" \
  || fail "automat.json po nieudanym sprawdzeniu"

run || fail "kolejny cykl bez zmian powinien skończyć się bez błędu"
run || true
[ "$(builds)" = 1 ] || fail "ten sam commit budowany ponownie bez zmiany automatu ($(builds))"

# Ręczne wdrożenie nowej kopii automatu - jedna nowa próba.
echo "# nowa wersja" >> "$H/firmware_tool.py"
run || true
[ "$(builds)" = 2 ] || fail "po zmianie automatu brak ponownej budowy ($(builds))"
run || true
[ "$(builds)" = 2 ] || fail "po zmianie automatu więcej niż jedna próba ($(builds))"

# Nowy commit firmware - nowa próba.
echo v2 > "$W/radio-firmware/x.c"; git -C "$W" commit -qam v2; push
run || true
[ "$(builds)" = 3 ] || fail "nowy commit nie zbudowany ($(builds))"

# --force zawsze buduje.
run --force || true
[ "$(builds)" = 4 ] || fail "--force nie zbudował ($(builds))"

# Udane sprawdzenie czyści znacznik niepowodzenia.
printf 'import sys\nsys.exit(0)\n' > "$H/firmware_tool.py"
run || fail "udana budowa: $(cat "$T/out")"
[ ! -e "$H/state/edge-failed" ] || fail "znacznik niepowodzenia został po udanej budowie"

# host_outdated: wdrożona kopia różna od gałęzi w build-all.sh i firmware_tool.py (atrapy), reszta zgodna.
out="$(HERE="$H" EDGE_SRC="$T/edge-src" bash -c 'source "$HERE/lib-repo.sh"; host_outdated | paste -sd" " -')"
[ "$out" = "build-all.sh firmware_tool.py" ] || fail "host_outdated: '$out'"
cp "$W/webflasher/build-all.sh" "$W/webflasher/firmware_tool.py" "$H/"
out="$(HERE="$H" EDGE_SRC="$T/edge-src" bash -c 'source "$HERE/lib-repo.sh"; host_outdated')"
[ -z "$out" ] || fail "host_outdated po wdrożeniu: '$out'"
echo "# zmiana w repozytorium" >> "$W/webflasher/update-edge.sh"; git -C "$W" commit -qam host; push
out="$(HERE="$H" EDGE_SRC="$T/edge-src" bash -c 'source "$HERE/lib-repo.sh"; host_outdated')"
[ "$out" = "update-edge.sh" ] || fail "host_outdated po zmianie w repozytorium: '$out'"
HERE="$H" EDGE_SRC="$T/edge-src" bash -c 'source "$HERE/lib-repo.sh"; state_set host-outdated "update-edge.sh"; state_set host-pending-since 2026-12-18T18:20:03Z; write_status'
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["outdated"]==["update-edge.sh"], d; assert d["outdated_since"]=="2026-12-18T18:20:03Z", d' "$T/fw/automat.json" \
  || fail "automat.json: $(cat "$T/fw/automat.json")"

echo "automat: wszystkie testy przeszły"
