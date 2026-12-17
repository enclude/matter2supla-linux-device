#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Buduje cały firmware radia publikowany na stronie wgrywania i w wydaniach GitHub - w kontenerze
# ESP-IDF przypiętym w <repozytorium>/webflasher/idf-image.txt, bez instalowania czegokolwiek.
# Ten sam skrypt działa w GitHub Actions (.github/workflows/firmware.yml) i na serwerze strony
# (update-edge.sh, wersja rozwojowa z gałęzi main).
#
# Użycie: webflasher/build-all.sh <katalog-repozytorium> <katalog-wyjściowy> <wersja> [<commit>] [stable|edge]
# Wynik: płaski katalog z obrazami, firmware.json i SHA256SUMS (webflasher/firmware_tool.py).
#
# Granica zaufania: ten skrypt (flagi `docker run`) pochodzi z wdrożonej kopii strony, a skrypty
# budowy uruchamiane w kontenerze - z budowanego repozytorium. Kontener działa bez uprawnień jądra
# poza CHOWN i DAC_OVERRIDE (zapis do katalogu wyjściowego należącego do użytkownika hosta), z no-new-privileges i z repozytorium tylko do odczytu; zapisuje wyłącznie katalog wyjściowy.
# TAR_OPTIONS=--no-same-owner: tar w kontenerze (root bez CAP_FOWNER) nie przenosi właściciela plików źródeł.
# Limity zasobów: M2S_BUILD_CPUS (np. 4), M2S_BUILD_MEMORY (np. 3g).
set -euo pipefail

SRC="$(cd "${1:?Użycie: $0 <repozytorium> <wyjście> <wersja> [commit] [kanał]}" && pwd)"
OUT_ARG="${2:?brak katalogu wyjściowego}"
VERSION="${3:?brak wersji}"
COMMIT="${4:-}"
CHANNEL="${5:-edge}"

[[ "$VERSION" =~ ^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}$ ]] || { echo "Nieprawidłowa wersja: $VERSION" >&2; exit 1; }
[ -z "$COMMIT" ] || [[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]] || { echo "Nieprawidłowy commit: $COMMIT" >&2; exit 1; }
[[ "$CHANNEL" =~ ^(stable|edge)$ ]] || { echo "Nieznany kanał: $CHANNEL" >&2; exit 1; }
IMAGE="${M2S_IDF_IMAGE:-$(grep -v '^\s*#' "$SRC/webflasher/idf-image.txt" | grep -m1 .)}"
[[ "$IMAGE" =~ ^espressif/idf:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$ ]] \
  || { echo "Obraz ESP-IDF musi być przypięty skrótem (espressif/idf:<tag>@sha256:...): $IMAGE" >&2; exit 1; }
for f in webflasher/build-inside.sh webflasher/build-firmware.sh webflasher/firmware_tool.py radio-firmware/build-docker.sh; do
  [ -f "$SRC/$f" ] || { echo "Brak $f w $SRC" >&2; exit 1; }
done

mkdir -p "$OUT_ARG"
OUT="$(cd "$OUT_ARG" && pwd)"
[ -z "$(ls -A "$OUT")" ] || { echo "Katalog wyjściowy $OUT nie jest pusty" >&2; exit 1; }

docker image inspect "$IMAGE" >/dev/null 2>&1 || docker pull -q "$IMAGE" >/dev/null
LIMITS=()
[ -n "${M2S_BUILD_CPUS:-}" ] && LIMITS+=(--cpus "$M2S_BUILD_CPUS")
[ -n "${M2S_BUILD_MEMORY:-}" ] && LIMITS+=(--memory "$M2S_BUILD_MEMORY")
NAME="m2s-fw-build-$$"
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
docker run --rm --name "$NAME" \
  --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --security-opt no-new-privileges --pids-limit 4096 "${LIMITS[@]}" \
  -v "$SRC:/repo:ro" -v "$SRC/radio-firmware:/src:ro" -v "$OUT:/dist" \
  -e M2S_FW_VERSION="$VERSION" -e M2S_COMMIT="$COMMIT" -e M2S_CHANNEL="$CHANNEL" \
  -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" -e TAR_OPTIONS=--no-same-owner \
  "$IMAGE" bash /repo/webflasher/build-inside.sh
