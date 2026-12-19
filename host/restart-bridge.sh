#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Cotygodniowy restart tylko działającego łącznika. Nie uruchamiaj zatrzymanej bramki.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Uruchom przez sudo" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
# shellcheck source=host/lib-safe-io.sh
. "$DIR/host/lib-safe-io.sh"
m2s_require_safe_layout
m2s_host_lock || { echo "Host zajęty - pomijam restart łącznika."; exit 0; }
running="$(docker compose ps --status running -q bridge)"
[ -n "$running" ] || { echo "Łącznik nie działa - pomijam restart."; exit 0; }
docker compose restart --no-deps bridge
