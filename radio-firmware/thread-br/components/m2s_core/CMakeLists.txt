# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Czysty C bez zależności od ESP-IDF - te same pliki kompiluje test na komputerze (test/run-host-tests.sh).
idf_component_register(SRCS "m2s_improv.c" "m2s_util.c" "m2s_claim.c" "m2s_api.c" "m2s_net.c" "m2s_sha256.c" "m2s_fw.c" "m2s_spinel.c" "m2s_zncp.c"
                       INCLUDE_DIRS "include")
