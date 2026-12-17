# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Strona do wgrywania firmware radia z przeglądarki (Web Serial, ESP Web Tools).
# Kontekst budowy to katalog główny repozytorium (docker-compose.yml: context ..); co do niego trafia,
# ustala Dockerfile.dockerignore obok tego pliku. Wymaga BuildKit (docker compose v2 albo docker buildx).
#
# Etapy:
#   ot-rcp      niezmieniony przykład ot_rcp z ESP-IDF: ESP32-C5/C6/H2, port UART i wbudowany USB
#               (radio Thread i radio Zigbee po USB - ten sam obraz),
#   fw-version  wersja firmware pudełka (fw-version.sh: argument M2S_FW_VERSION, .git albo fw-version.txt),
#   thread-br   firmware pudełka radiowego z radio-firmware/ (ESP32-C6 i C5, router graniczny Thread z Wi-Fi),
#               budowany tym samym skryptem co ręcznie (radio-firmware/build-docker.sh, tryb --inside),
#   webtools    ESP Web Tools z rejestru npm ze sprawdzeniem sumy,
#   ostatni     nginx ze stroną z site/, krojami i ikoną z docs/wspolne/ oraz firmware.

# Ten sam obraz ESP-IDF dla obu rodzin firmware, przypięty skrótem: zmiana wymaga świadomej edycji
# (nowy skrót: `docker pull espressif/idf:release-v5.5`, potem `docker image inspect ... --format '{{.RepoDigests}}'`).
ARG IDF_IMAGE=espressif/idf:release-v5.5@sha256:882e5083f193404e29269856a088a60ce5c50e94eca65dfc079accf96ed1d3e6

FROM ${IDF_IMAGE} AS ot-rcp
SHELL ["/bin/bash", "-c"]
COPY webflasher/build-firmware.sh /build-firmware.sh
RUN . "$IDF_PATH/export.sh" >/dev/null && bash /build-firmware.sh /out

FROM ${IDF_IMAGE} AS fw-version
ARG M2S_FW_VERSION=
# Cały (odfiltrowany) kontekst tylko na czas tego kroku: .git albo fw-version.txt. Wynik to jeden wiersz;
# gdy się nie zmieni, kolejne etapy biorą firmware z cache.
RUN --mount=type=bind,target=/ctx M2S_FW_VERSION="$M2S_FW_VERSION" bash /ctx/webflasher/fw-version.sh /ctx > /fw-version.txt \
 && echo "firmware pudełka: $(cat /fw-version.txt)"

FROM ${IDF_IMAGE} AS thread-br
SHELL ["/bin/bash", "-c"]
COPY radio-firmware/ /src/
COPY --from=fw-version /fw-version.txt /fw-version.txt
RUN mkdir -p /out && M2S_FW_VERSION="$(cat /fw-version.txt)" HOST_UID=0 HOST_GID=0 bash /src/build-docker.sh --inside

FROM alpine:3.21 AS webtools
ARG EWT_VERSION=10.5.2
ARG EWT_SHA256=35681b4f1910a95f51a592ad9701f059ff60d2902ad94df9e1ad7ee59ab6b7ca
RUN wget -q -O /ewt.tgz "https://registry.npmjs.org/esp-web-tools/-/esp-web-tools-${EWT_VERSION}.tgz" \
 && echo "${EWT_SHA256}  /ewt.tgz" | sha256sum -c - \
 && mkdir /ewt && tar -xzf /ewt.tgz -C /ewt --strip-components=1

FROM nginx:1.27-alpine
COPY webflasher/nginx.conf /etc/nginx/conf.d/default.conf
COPY webflasher/site/ /usr/share/nginx/html/
COPY docs/wspolne/ /usr/share/nginx/html/wspolne/
COPY --from=webtools /ewt/dist/web/ /usr/share/nginx/html/ewt/
COPY --from=webtools /ewt/LICENSE /usr/share/nginx/html/ewt/LICENSE
COPY --from=ot-rcp /out/ /usr/share/nginx/html/firmware/ot-rcp/
COPY --from=thread-br /out/ /usr/share/nginx/html/firmware/thread-br/
