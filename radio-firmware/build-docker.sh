#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Buduje firmware pudełka radiowego (router graniczny Thread z Wi-Fi) dla ESP32-C6 i ESP32-C5
# w obrazie espressif/idf:release-v5.5 - bez instalowania ESP-IDF.
#
# Użycie: ./radio-firmware/build-docker.sh <katalog-wyjściowy>
#
# Wynik w katalogu wyjściowym:
#   m2s-thread-br-<układ>.bin        scalony obraz do wgrania od adresu 0 (bootloader, partycje, aplikacja)
#   m2s-thread-br-<układ>-ota.bin    sama aplikacja - do aktualizacji przez POST /api/ota
#   partitions-<układ>.csv, size-<układ>.txt   układ partycji i rozmiary
#   manifest.json                    manifest dla ESP Web Tools (z Improv do ustawienia Wi-Fi)
#   version.txt, idf-version.txt, SHA256SUMS
# Katalogi budowy są w /tmp kontenera (nie w repozytorium). Najpierw uruchamiane są testy
# czystego C (thread-br/test/run-host-tests.sh).
set -euo pipefail

TARGETS=(esp32c6 esp32c5)
IMAGE="${M2S_IDF_IMAGE:-espressif/idf:release-v5.5}"

if [ "${1:-}" != "--inside" ]; then
  OUT_ARG="${1:?Użycie: $0 <katalog-wyjściowy>}"
  HERE="$(cd "$(dirname "$0")" && pwd)"
  mkdir -p "$OUT_ARG"
  OUT="$(cd "$OUT_ARG" && pwd)"
  # Wersja z git describe całego repozytorium (np. v0.6.0-12-gabc1234, z -dirty przy zmianach).
  VERSION="$(git -C "$HERE" describe --tags --always --dirty 2>/dev/null || echo unknown)"
  NAME="m2s-radio-build-$$"
  trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
  docker run --rm --name "$NAME" \
    -v "$HERE:/src:ro" -v "$OUT:/out" \
    -e M2S_FW_VERSION="$VERSION" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    "$IMAGE" bash /src/build-docker.sh --inside
  exit 0
fi

# ---------------- w kontenerze ----------------
. "$IDF_PATH/export.sh" >/dev/null
declare -A FAMILY=([esp32c5]=ESP32-C5 [esp32c6]=ESP32-C6)
IDF_VERSION="$(git -C "$IDF_PATH" describe --tags --always 2>/dev/null || echo unknown)"
echo "Firmware $M2S_FW_VERSION, ESP-IDF $IDF_VERSION"

echo "== testy czystego C"
ASAN_OPTIONS=detect_leaks=0 bash /src/thread-br/test/run-host-tests.sh

builds=()
for target in "${TARGETS[@]}"; do
  echo "== $target"
  work="/tmp/m2s-thread-br-$target"
  rm -rf "$work"
  mkdir -p "$work"
  (cd /src/thread-br && tar --exclude=build --exclude=managed_components --exclude=sdkconfig \
      --exclude=sdkconfig.old --exclude=dependencies.lock -cf - .) | tar -xf - -C "$work"
  cd "$work"
  idf.py set-target "$target" >/dev/null
  idf.py build > "/tmp/build-$target.log" 2>&1 || { tail -60 "/tmp/build-$target.log"; exit 1; }
  for opt in CONFIG_OPENTHREAD_RADIO_NATIVE CONFIG_ESP_COEX_SW_COEXIST_ENABLE CONFIG_OPENTHREAD_BORDER_ROUTER \
             CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE; do
    grep -q "^$opt=y" sdkconfig || { echo "$target: brak $opt=y w sdkconfig" >&2; exit 1; }
  done
  name="m2s-thread-br-$target"
  (cd build && python -m esptool --chip "$target" merge_bin -o "/out/$name.bin" @flash_args >/dev/null)
  cp build/m2s_thread_br.bin "/out/$name-ota.bin"
  python "$IDF_PATH/components/partition_table/gen_esp32part.py" build/partition_table/partition-table.bin \
    > "/out/partitions-$target.csv"
  idf.py size > "/out/size-$target.txt" 2>&1
  # Statyczne zajęcie wewnętrznej RAM (DIRAM na C6, HP SRAM na C5): reszta to sterta dla Wi-Fi,
  # OpenThread, mDNS i HTTP. Powyżej 75% budowa jest przerywana.
  ram_pct="$(grep -E "^│ (DIRAM|HP SRAM) " "/out/size-$target.txt" | head -1 | awk -F'│' '{gsub(/ /,"",$4); print $4}')"
  echo "  statyczne zajęcie wewnętrznej RAM: ${ram_pct:-?}%"
  if [ -z "$ram_pct" ] || awk "BEGIN{exit !($ram_pct > 75)}"; then
    echo "$target: za mało wolnej RAM na stertę (${ram_pct:-nieznane}%)" >&2; exit 1
  fi
  grep -E "partition|bootloader binary size|binary size" "/tmp/build-$target.log" | sed "s/^/  /" || true
  echo "  scalony obraz: $(stat -c %s "/out/$name.bin") B, aplikacja: $(stat -c %s "/out/$name-ota.bin") B"
  builds+=("    {\"chipFamily\": \"${FAMILY[$target]}\", \"parts\": [{\"path\": \"$name.bin\", \"offset\": 0}]}")
done

{
  echo '{'
  echo '  "name": "Matter2Supla - pudełko radiowe Thread (router graniczny z Wi-Fi)",'
  echo "  \"version\": \"$M2S_FW_VERSION\","
  echo '  "new_install_prompt_erase": true,'
  echo '  "new_install_improv_wait_time": 15,'
  echo '  "builds": ['
  for i in "${!builds[@]}"; do
    sep=','; [ "$i" -eq $((${#builds[@]} - 1)) ] && sep=''
    echo "${builds[$i]}$sep"
  done
  echo '  ]'
  echo '}'
} > /out/manifest.json
echo "$M2S_FW_VERSION" > /out/version.txt
echo "$IDF_VERSION" > /out/idf-version.txt
(cd /out && sha256sum ./*.bin > SHA256SUMS)
chown -R "$HOST_UID:$HOST_GID" /out
echo "Gotowe."
