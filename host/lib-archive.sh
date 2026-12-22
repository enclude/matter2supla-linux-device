# shellcheck shell=bash
# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later
# Wspólne funkcje skryptów host/*: kontrola archiwum kopii zapasowej przed rozpakowaniem (jako root)
# i nazwy kopii. Te same reguły ma łącznik (bridge/src/m2s_bridge/maintenance.py, check_archive):
#
#   - tylko zwykłe pliki i katalogi: bez dowiązań symbolicznych i twardych, urządzeń, FIFO,
#   - tylko data/..., config/... i plik .env; bez ścieżek bezwzględnych, „.”, „..” i pustych elementów,
#     nazwy z drukowalnych znaków ASCII (bez „\”), ścieżka najwyżej 1024 bajty, element najwyżej 255
#     (dłuższe GNU tar może odmówić rozpakować: „File name too long”),
#   - bez bitów setuid, setgid i sticky,
#   - limit rozmiaru po rozpakowaniu i liczby elementów; archiwum musi mieć data/ i config/.
#
# Plik jest dołączany przez `source`, sam niczego nie robi.

M2S_BACKUP_NAME_RE='^m2s-(backup|manual|reset|upload)-[0-9]{8}-[0-9]{6}\.tar\.gz$'
M2S_ARCHIVE_MAX_TOTAL="${M2S_RESTORE_MAX_TOTAL:-4294967296}"   # 4 GB po rozpakowaniu
M2S_ARCHIVE_MAX_MEMBERS="${M2S_RESTORE_MAX_MEMBERS:-200000}"
M2S_ARCHIVE_MAX_PATH=1024   # host/lib-safe-io.py (PACK_MAX_PATH) pakuje w tym limicie

m2s_archive_text() {   # nazwa z archiwum do komunikatu: tylko bezpieczne znaki, najwyżej 120
  printf '%s' "$1" | LC_ALL=C tr -c 'A-Za-z0-9._/:=+ -' '?' | head -c 120
}

m2s_valid_backup_name() {   # m2s_valid_backup_name <nazwa>: sama nazwa pliku w formacie host/backup.sh
  [[ "$1" =~ $M2S_BACKUP_NAME_RE ]]
}

m2s_check_archive() {   # m2s_check_archive <plik>: 0 - można rozpakować; inaczej powód na stderr
  local file="$1" names verbose bad
  [ -f "$file" ] && [ ! -L "$file" ] || { echo "archiwum $file nie jest zwykłym plikiem" >&2; return 1; }
  names="$(LC_ALL=C tar --quoting-style=escape -tzf "$file" 2>/dev/null)" \
    || { echo "to nie jest poprawne archiwum .tar.gz: $file" >&2; return 1; }
  verbose="$(LC_ALL=C tar --quoting-style=escape --numeric-owner -tvzf "$file" 2>/dev/null)" \
    || { echo "to nie jest poprawne archiwum .tar.gz: $file" >&2; return 1; }
  if [ "$(printf '%s\n' "$names" | wc -l)" -gt "$M2S_ARCHIVE_MAX_MEMBERS" ]; then
    echo "za dużo elementów w archiwum (najwyżej $M2S_ARCHIVE_MAX_MEMBERS)" >&2; return 1
  fi
  # Nazwy: drukowalne ASCII bez „\” (tryb escape zamienia znaki sterujące i spoza ASCII na „\...”).
  bad="$(printf '%s\n' "$names" | LC_ALL=C grep -Ev '^(\.env|(data|config)(/[^/\\]+)*/?)$' | head -1 || true)"
  [ -z "$bad" ] || { echo "niedozwolony element archiwum: $(m2s_archive_text "$bad")" >&2; return 1; }
  bad="$(printf '%s\n' "$names" | LC_ALL=C grep -E '(^|/)\.{1,2}(/|$)|[^ -~]' | head -1 || true)"
  [ -z "$bad" ] || { echo "niedozwolony element ścieżki: $(m2s_archive_text "$bad")" >&2; return 1; }
  bad="$(printf '%s\n' "$names" | LC_ALL=C awk -F/ -v max="$M2S_ARCHIVE_MAX_PATH" '
    { p = $0; sub(/\/$/, "", p)
      if (length(p) > max) { print; exit }
      for (i = 1; i <= NF; i++) if (length($i) > 255) { print; exit } }')"
  [ -z "$bad" ] || { echo "za długa ścieżka w archiwum (najwyżej $M2S_ARCHIVE_MAX_PATH bajtów, element 255): $(m2s_archive_text "$bad")" >&2; return 1; }
  # Rodzaje i uprawnienia: pierwszy znak „-” (plik) albo „d” (katalog), bez s/S/t/T; suma rozmiarów.
  bad="$(printf '%s\n' "$verbose" | LC_ALL=C awk -v max="$M2S_ARCHIVE_MAX_TOTAL" '
    { t = substr($1, 1, 1)
      if (t != "-" && t != "d") { print "niedozwolony rodzaj elementu (dowiązanie, urządzenie): " $0; exit }
      if ($1 ~ /[sStT]/) { print "bity setuid/setgid/sticky: " $0; exit }
      if ($3 !~ /^[0-9]+$/) { print "nieczytelny rozmiar: " $0; exit }
      total += $3
      if (total > max) { print "archiwum po rozpakowaniu przekracza limit"; exit } }')"
  [ -z "$bad" ] || { m2s_archive_text "$bad" >&2; echo >&2; return 1; }
  # Bez potoku: grep -q kończy po pierwszym trafieniu, a przy pipefail „Broken pipe” nadawcy dawał fałszywą odmowę.
  grep -qE '^data(/|$)' <<<"$names" && grep -qE '^config(/|$)' <<<"$names" \
    || { echo "to nie wygląda na kopię bramki (brak katalogów data/ i config/)" >&2; return 1; }
  return 0
}

m2s_archive_has() {   # m2s_archive_has <plik> <element>: czy archiwum ma dany plik
  # Bez -q: grep czyta całą listę, więc tar nie dostaje SIGPIPE (pipefail).
  LC_ALL=C tar --quoting-style=escape -tzf "$1" 2>/dev/null | grep -xF "$2" >/dev/null
}
