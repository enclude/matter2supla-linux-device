#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Buduje firmware pudełek radiowych dla ESP32-C6 i ESP32-C5 w obrazie espressif/idf:release-v5.5 -
# bez instalowania ESP-IDF. Trzy rodzaje z jednego kodu (thread-br/):
#   thread-br   router graniczny Thread z Wi-Fi,
#   zigbee-ncp  koordynator Zigbee na układzie (esp-zigbee-lib), protokół M2S-ZNCP przez TLS albo port szeregowy,
#   zigbee-rcp  radio 802.15.4 dla stosu Zigbee na serwerze (Spinel przez TLS) - wycofane ze strony wgrywania.
#
# Użycie: ./radio-firmware/build-docker.sh <katalog-wyjściowy>
# Tylko część: M2S_KINDS="zigbee-ncp" M2S_TARGETS="esp32c5" ./radio-firmware/build-docker.sh <katalog>
#
# Wariant XIAO ESP32-C6 z przełącznikiem anteny i konsolą USB Serial/JTAG:
# M2S_XIAO=1 M2S_KINDS=zigbee-ncp ./radio-firmware/build-docker.sh /tmp/m2s-xiao
# Użyj osobnego katalogu (osobne manifesty). Warianty M2S_XIAO=1 i M2S_Z2M_KEYS=1 budują się w obrazie przypiętym
# w webflasher/idf-image.txt; inny obraz wskazuje M2S_IDF_IMAGE.
#
# Wynik w katalogu wyjściowym (<rodzaj> = thread-br, zigbee-ncp albo zigbee-rcp):
#   m2s-<rodzaj>-<układ>.bin        scalony obraz do wgrania od adresu 0 (bootloader, partycje, aplikacja)
#   m2s-<rodzaj>-<układ>-ota.bin    sama aplikacja - do aktualizacji przez POST /api/ota
#   partitions-<rodzaj>-<układ>.csv, size-<rodzaj>-<układ>.txt   układ partycji i rozmiary
#   manifest.json (thread-br), manifest-zigbee-ncp.json, manifest-zigbee-rcp.json   manifesty ESP Web Tools (z Improv do Wi-Fi)
#   version.txt, idf-version.txt, SHA256SUMS
# Katalogi budowy są w /tmp kontenera (nie w repozytorium). Najpierw uruchamiane są testy
# czystego C (thread-br/test/run-host-tests.sh).
#
# Podpisane obrazy (opcja): M2S_SIGNING_KEY=/ścieżka/klucz.pem ./radio-firmware/build-docker.sh <katalog>
# Klucz RSA-3072 w PEM (schemat Secure Boot V2 RSA, bez sprzętowego Secure Boot) jest podłączany
# do kontenera tylko do odczytu i nie trafia do katalogu wyjściowego. Firmware zbudowany z kluczem
# przyjmuje przez OTA wyłącznie obrazy podpisane tym samym kluczem. Bez zmiennej - obrazy
# niepodpisane (każdy, kto ma token pudełka, może wgrać dowolny obraz tego projektu). README: „OTA”.
set -euo pipefail

XIAO="${M2S_XIAO:-0}"
Z2M_KEYS="${M2S_Z2M_KEYS:-0}"
if [ "$Z2M_KEYS" != 0 ] && { [ "$Z2M_KEYS" != 1 ] || { [ "$XIAO" != 1 ] && [ "${M2S_TARGETS:-}" != esp32c5 ]; } || [ "${M2S_KINDS:-}" != zigbee-ncp ]; }; then
  echo "Wariant M2S_Z2M_KEYS=1 wymaga (M2S_XIAO=1 lub M2S_TARGETS=esp32c5 z Wi-Fi 5 GHz) i M2S_KINDS=zigbee-ncp" >&2
  exit 1
fi
DEFAULT_TARGETS="esp32c6 esp32c5"
if [ "$XIAO" = 1 ]; then
  DEFAULT_TARGETS=esp32c6
  [ "${M2S_TARGETS:-esp32c6}" = esp32c6 ] || { echo "XIAO wymaga M2S_TARGETS=esp32c6" >&2; exit 1; }
elif [ "$XIAO" != 0 ]; then
  echo "M2S_XIAO przyjmuje 0 lub 1" >&2
  exit 1
fi
read -r -a TARGETS <<< "${M2S_TARGETS:-$DEFAULT_TARGETS}"
read -r -a KINDS <<< "${M2S_KINDS:-thread-br zigbee-ncp zigbee-rcp}"
IMAGE="${M2S_IDF_IMAGE:-espressif/idf:release-v5.5}"

if [ "${1:-}" != "--inside" ]; then
  OUT_ARG="${1:?Użycie: $0 <katalog-wyjściowy>}"
  HERE="$(cd "$(dirname "$0")" && pwd)"
  if { [ "$Z2M_KEYS" = 1 ] || [ "$XIAO" = 1 ]; } && [ -z "${M2S_IDF_IMAGE:-}" ]; then
    # Warianty spoza webflasher/build-all.sh: ten sam obraz co zwykły zestaw. C5 5 GHz używa też wewnętrznych
    # funkcji sterownika 802.15.4.
    IMAGE="$(grep -m1 '^espressif/idf:.*@sha256:' "$HERE/../webflasher/idf-image.txt")"
  fi
  mkdir -p "$OUT_ARG"
  OUT="$(cd "$OUT_ARG" && pwd)"
  # Wersja z git describe całego repozytorium (np. v0.6.0-12-gabc1234, z -dirty przy zmianach).
  VERSION="$(git -C "$HERE" describe --tags --always --dirty 2>/dev/null || echo unknown)"
  if [ "$Z2M_KEYS" = 1 ]; then
    if [ "$XIAO" = 1 ]; then VERSION="${VERSION:0:17}-xiao-z2m211"
    else VERSION="${VERSION:0:16}-c5-z2m211-5g"; fi
  elif [ "$XIAO" = 1 ]; then
    VERSION="${VERSION:0:26}-xiao"
  fi
  NAME="m2s-radio-build-$$"
  KEY_ARGS=()
  if [ -n "${M2S_SIGNING_KEY:-}" ]; then
    KEY="$(cd "$(dirname "$M2S_SIGNING_KEY")" && pwd)/$(basename "$M2S_SIGNING_KEY")"
    [ -r "$KEY" ] || { echo "Nie mogę odczytać klucza: $M2S_SIGNING_KEY" >&2; exit 1; }
    case "$KEY" in "$HERE"/*|"$OUT"/*) echo "Klucz nie może leżeć w repozytorium ani w katalogu wyjściowym" >&2; exit 1;; esac
    KEY_ARGS=(-v "$KEY:/key/signing.pem:ro" -e M2S_SIGNED=1)
  fi
  trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
  docker run --rm --name "$NAME" \
    -v "$HERE:/src:ro" -v "$OUT:/out" "${KEY_ARGS[@]}" \
    -e M2S_FW_VERSION="$VERSION" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    -e M2S_Z2M_KEYS="$Z2M_KEYS" -e M2S_XIAO="$XIAO" -e M2S_TARGETS="${TARGETS[*]}" -e M2S_KINDS="${KINDS[*]}" \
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

declare -A builds=()
for kind in "${KINDS[@]}"; do
for target in "${TARGETS[@]}"; do
  echo "== $kind $target"
  work="/tmp/m2s-$kind-$target"
  rm -rf "$work"
  mkdir -p "$work"
  (cd /src/thread-br && tar --exclude=build --exclude=managed_components --exclude=sdkconfig \
      --exclude=sdkconfig.old --exclude=dependencies.lock -cf - .) | tar -xf - -C "$work"
  cd "$work"
  if [ "$Z2M_KEYS" = 1 ]; then
    # Tylko w tymczasowej kopii. Domyślna wersja 2.0.5 obsługuje ponowne skojarzenia pilotów,
    # a dla 2.1.1 robi to main/zncp_join.c (zigbee-join-patch.sh po pobraniu biblioteki).
    echo CONFIG_M2S_ZB_JOIN_RESTART=y >> sdkconfig.defaults
    if [ "$target" = esp32c5 ]; then echo CONFIG_M2S_C5_5G_ONLY=y >> sdkconfig.defaults; fi
    component=zigbee-components/m2s_zigbee/idf_component.yml
    sed -i 's/^  espressif\/esp-zigbee-lib: "==2\.0\.5"$/  espressif\/esp-zigbee-lib: "==2.1.1"/' "$component"
    grep -Fxq '  espressif/esp-zigbee-lib: "==2.1.1"' "$component"
  fi
  if [ "$XIAO" = 1 ]; then
    sed -i '/^CONFIG_ESP_CONSOLE_UART_DEFAULT=/d' sdkconfig.defaults
    printf '%s\n' CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y CONFIG_ESP_CONSOLE_SECONDARY_NONE=y \
      CONFIG_M2S_XIAO_EXTERNAL_ANTENNA=y >> sdkconfig.defaults
  fi
  if [ "${M2S_SIGNED:-0}" = 1 ]; then
    # Sprawdzanie podpisu przy aktualizacji, bez sprzętowego Secure Boot (bootloader i eFuse bez zmian).
    printf '%s\n' "CONFIG_SECURE_SIGNED_APPS_NO_SECURE_BOOT=y" "CONFIG_SECURE_SIGNED_APPS_RSA_SCHEME=y" \
      "CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT=y" "CONFIG_SECURE_BOOT_BUILD_SIGNED_BINARIES=y" \
      "CONFIG_SECURE_BOOT_SIGNING_KEY=\"/key/signing.pem\"" >> sdkconfig.defaults
  fi
  log="/tmp/build-$kind-$target.log"
  idf.py -DM2S_BOX_KIND="$kind" set-target "$target" >/dev/null
  if [ "$Z2M_KEYS" = 1 ]; then
    bash zigbee-join-patch.sh "managed_components/espressif__esp-zigbee-lib/lib/$target/libesp-zigbee-core.zczr.release.a"
  fi
  idf.py -DM2S_BOX_KIND="$kind" build > "$log" 2>&1 || { tail -60 "$log"; exit 1; }
  if [ "$kind" = zigbee-rcp ]; then
    opts=(CONFIG_M2S_BOX_ZIGBEE_RCP CONFIG_OPENTHREAD_RADIO CONFIG_OPENTHREAD_RCP_UART)
    project=m2s_zigbee_rcp
  elif [ "$kind" = zigbee-ncp ]; then
    opts=(CONFIG_M2S_BOX_ZIGBEE_NCP CONFIG_ZB_ENABLED CONFIG_ZB_ZCZR)
    project=m2s_zigbee_ncp
  else
    opts=(CONFIG_OPENTHREAD_RADIO_NATIVE CONFIG_OPENTHREAD_BORDER_ROUTER)
    project=m2s_thread_br
  fi
  if [ "$XIAO" = 1 ]; then
    opts+=(CONFIG_M2S_XIAO_EXTERNAL_ANTENNA CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
  fi
  if [ "$Z2M_KEYS" = 1 ]; then
    opts+=(CONFIG_M2S_ZB_JOIN_RESTART)
    riscv32-esp-elf-objdump -d "build/$project.elf" | python3 -I test/check-join-elf.py
  fi
  if [ "$Z2M_KEYS" = 1 ] && [ "$target" = esp32c5 ]; then
    opts+=(CONFIG_M2S_C5_5G_ONLY CONFIG_IEEE802154_TXRX_STATISTIC)
    riscv32-esp-elf-objdump -dt "build/$project.elf" | python3 -I test/check-tx-elf.py
  fi
  for opt in "${opts[@]}" CONFIG_ESP_COEX_SW_COEXIST_ENABLE CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE \
             CONFIG_ESP_HTTPS_SERVER_ENABLE; do
    grep -q "^$opt=y" sdkconfig || { echo "$kind $target: brak $opt=y w sdkconfig" >&2; exit 1; }
  done
  if [ "${M2S_SIGNED:-0}" = 1 ]; then
    grep -q "^CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT=y" sdkconfig || { echo "$target: podpis nie włączony" >&2; exit 1; }
    echo "  obraz podpisany, OTA przyjmuje tylko obrazy z tym samym kluczem"
  fi
  name="m2s-$kind-$target"
  if [ "$XIAO" = 1 ]; then name="$name-xiao"; fi
  if [ "$Z2M_KEYS" = 1 ]; then name="$name-z2m211"; [ "$target" != esp32c5 ] || name="$name-5g"; fi
  (cd build && python -m esptool --chip "$target" merge_bin -o "/out/$name.bin" @flash_args >/dev/null)
  cp "build/$project.bin" "/out/$name-ota.bin"
  python "$IDF_PATH/components/partition_table/gen_esp32part.py" build/partition_table/partition-table.bin \
    > "/out/partitions-$kind-$target.csv"
  idf.py -DM2S_BOX_KIND="$kind" size > "/out/size-$kind-$target.txt" 2>&1
  # Statyczne zajęcie wewnętrznej RAM (DIRAM na C6, HP SRAM na C5): reszta to sterta dla Wi-Fi,
  # OpenThread, mDNS i HTTP. Powyżej 75% budowa jest przerywana.
  ram_pct="$(grep -E "^│ (DIRAM|HP SRAM) " "/out/size-$kind-$target.txt" | head -1 | awk -F'│' '{gsub(/ /,"",$4); print $4}')"
  echo "  statyczne zajęcie wewnętrznej RAM: ${ram_pct:-?}%"
  if [ -z "$ram_pct" ] || awk "BEGIN{exit !($ram_pct > 75)}"; then
    echo "$kind $target: za mało wolnej RAM na stertę (${ram_pct:-nieznane}%)" >&2; exit 1
  fi
  grep -E "partition|bootloader binary size|binary size" "$log" | sed "s/^/  /" || true
  echo "  scalony obraz: $(stat -c %s "/out/$name.bin") B, aplikacja: $(stat -c %s "/out/$name-ota.bin") B"
  builds[$kind]+="${builds[$kind]:+,
}    {\"chipFamily\": \"${FAMILY[$target]}\", \"parts\": [{\"path\": \"$name.bin\", \"offset\": 0}]}"
done
done

declare -A TITLE=([thread-br]="pudełko radiowe Thread (router graniczny z Wi-Fi)"
                  [zigbee-rcp]="pudełko radiowe Zigbee (radio 802.15.4 po Wi-Fi, wycofane)"
                  [zigbee-ncp]="pudełko Zigbee (koordynator na układzie, po Wi-Fi)")
for kind in "${KINDS[@]}"; do
  manifest=/out/manifest.json
  [ "$kind" = thread-br ] || manifest="/out/manifest-$kind.json"
  {
    echo '{'
    echo "  \"name\": \"Matter2Supla - ${TITLE[$kind]}\","
    echo "  \"version\": \"$M2S_FW_VERSION\","
    echo '  "new_install_prompt_erase": true,'
    echo '  "new_install_improv_wait_time": 15,'
    echo '  "builds": ['
    echo "${builds[$kind]}"
    echo '  ]'
    echo '}'
  } > "$manifest"
done
if [ "${M2S_SIGNED:-0}" = 1 ]; then echo "$M2S_FW_VERSION signed" > /out/version.txt; else echo "$M2S_FW_VERSION" > /out/version.txt; fi
echo "$IDF_VERSION" > /out/idf-version.txt
(cd /out && sha256sum ./*.bin > SHA256SUMS)
chown -R "$HOST_UID:$HOST_GID" /out
echo "Gotowe."
