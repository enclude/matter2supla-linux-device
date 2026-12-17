# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Strona do wgrywania firmware radia z przeglądarki (Web Serial, ESP Web Tools): nginx ze stroną z site/,
# krojami i ikoną z docs/wspolne/ oraz ESP Web Tools. Firmware NIE jest w obrazie - kontener dostaje
# katalog kanałów (stable/edge/current) z serwera tylko do odczytu (docker-compose.yml: FIRMWARE_DIR),
# a wypełnia go auto-update.sh. Dzięki temu nowa wersja firmware nie wymaga przebudowy obrazu.
# Kontekst budowy to katalog główny repozytorium (docker-compose.yml: context ..); co do niego trafia,
# ustala Dockerfile.dockerignore obok tego pliku.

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
RUN mkdir -p /usr/share/nginx/html/firmware
