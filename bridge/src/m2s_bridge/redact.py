# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ukrywanie danych w tekstach diagnostycznych strony `/dev` panelu (zgłoszenie, plik, podgląd na żywo).

Dwa poziomy, oba w łączniku - przeglądarka dostaje tekst już po nich:

- `scrub` - ZAWSZE, bez względu na ustawienie „ukryj dane prywatne”: hasła i sekrety zgłoszone łącznikowi
  (`logs.add_secret`: hasło Wi-Fi, tokeny pudełek, klucze Pushover, hasło panelu, dataset Thread), wartości
  przy kluczach w rodzaju `password`, `token`, `authkey`, `network key`, `pskc`, `passcode`, `credentials`,
  nagłówki `Authorization`, ciasteczko sesji, bloki PEM (klucze prywatne i certyfikaty), kody parowania
  Matter (`MT:...` i kody ręczne 11/21 cyfr ze zgodną cyfrą kontrolną), długie ciągi szesnastkowe
  (od 32 znaków: GUID i AuthKey SUPLA, klucz sieci Thread, PSKc, dataset, klucze) i długie ciągi base64
  (klucze fabric w plikach kontrolera).
- `anonymize` - gdy zaznaczone „ukryj dane prywatne” (domyślnie): wartości poznane z danych bramki
  (`learn_*`: nazwy sieci Wi-Fi i Thread, serwer i e-mail SUPLA, nazwy hosta, numery seryjne, nazwy kanałów,
  identyfikatory pudełek) i wzorce: adresy e-mail, IPv4 (zostają dwie pierwsze liczby), IPv6, MAC (zostaje
  część producenta), adresy IEEE/EUI-64 urządzeń Zigbee (stały pseudonim w obrębie jednego tekstu, także
  w postaci klucza węzła łącznika), PAN ID, rozszerzony PAN ID i inne 16-znakowe identyfikatory, nazwy
  `.local`, `OpenThread-xxxx`, `m2s-radio-xxxxxx`, odciski certyfikatów (zostają 4 bajty).

Ukrywanie działa na znanych wzorcach - dlatego strona pokazuje tekst przed wysłaniem. Pseudonimy (np.
`[IEEE 2]`, `[nazwa 3]`) są stałe w obrębie jednego `Redactor`, więc w zgłoszeniu da się powiązać wiersze
dziennika z listą urządzeń.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from . import logs

HIDDEN = "[ukryte]"
CODE_HIDDEN = "[kod parowania - ukryty]"
MIN_PRIVATE_LEN = 3   # krótszych wartości (np. nazwa „TV”) nie zastępujemy - pasowałyby do zwykłego tekstu
MIN_NAME_LEN = 4      # nazwy kanałów i urządzeń: krótsze bywają zwykłymi słowami
ZIGBEE_KEY_BASE = 1 << 64   # jak config.ZIGBEE_KEY_BASE (klucz węzła Zigbee = 2**64 + IEEE)

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Blok PEM: do linii END; bez niej (ucięty wiersz dziennika) - do końca wiersza.
_PEM = re.compile(r"-----BEGIN ([A-Z0-9 ]{1,40})-----(?:.{0,20000}?-----END \1-----|[^\n]*)", re.S)
_PAIRING_QR = re.compile(r"MT:[A-Za-z0-9.\-*]{4,}")
_MANUAL_CODE = re.compile(r"(?<![\w.:/-])(\d{4})([ -]?)(\d{3})\2(\d{4})(?:\2(\d{5})\2(\d{5}))?(?![\w.:/-])")
_AUTH_HEADER = re.compile(r"\b(Authorization\s*[:=]\s*[\"']?\s*(?:(?:Basic|Bearer|Digest)\s+)?)"
                          r"(?!(?:Basic|Bearer|Digest)\b)[A-Za-z0-9+/=._~-]+", re.I)
_BEARER = re.compile(r"\b(Bearer|Basic)(\s+)[A-Za-z0-9+/=._~-]{8,}")
_SESSION_COOKIE = re.compile(r"\b(m2s_session\s*=\s*)[^\s;,\"']+")
# Wartość przy kluczu z sekretem: `klucz: wartość`, `klucz=wartość`, `"klucz": "wartość"`, `'klucz': 'wartość'`.
_SECRET_KEYS = (
    r"password|passwd|passphrase|pass|pwd|credentials|secret|client_?secret|token|access_?token|refresh_?token"
    r"|api_?key|user_?key|app_?key|auth_?key|authkey|private_?key|network[ _-]?key|networkkey|psk|pskc|wpa_?psk"
    r"|passcode|pin_?code|setup_?pin(?:_?code)?|setuppincode|dataset|active_?dataset|operational_?dataset|tlvs"
    r"|ipk|epoch_?key\d*|noc|icac|rcac|cookie"
)
_SECRET_VALUE = re.compile(
    rf"(?<![A-Za-z0-9])((?:{_SECRET_KEYS})[\"']?\s*(?:[:=]|=>)\s*)(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|[^\s,;}}\])\[][^\s,;}}\])]*)",
    re.I,
)
_HEX_SECRET = re.compile(r"(?<![0-9A-Za-z])(?:0x)?([0-9A-Fa-f]{32,})(?![0-9A-Za-z])")
# Ciągi base64 (klucze fabric w plikach kontrolera, klucze w JSON): długie, z cyframi i obiema wielkościami liter.
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])")
_NOT_SECRET_WORDS = {"true", "false", "null", "none", "yes", "no", "tak", "nie", "brak", "0", "1", "''", '""'}

# --- anonimizacja ---------------------------------------------------------------------------------------
_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_FINGERPRINT = re.compile(r"(?<![0-9A-Fa-f:])((?:[0-9A-Fa-f]{2}:){4})(?:[0-9A-Fa-f]{2}:){11,59}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
_EUI64 = re.compile(r"(?<![0-9A-Fa-f:])((?:[0-9A-Fa-f]{2}[:-]){7}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:])")
_MAC = re.compile(r"(?<![0-9A-Fa-f:-])([0-9A-Fa-f]{2}([:-])[0-9A-Fa-f]{2}\2[0-9A-Fa-f]{2})\2[0-9A-Fa-f]{2}\2[0-9A-Fa-f]{2}\2"
                  r"[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
# Do 9 grup: pełny adres z portem bez nawiasów (np. „ENETUNREACH fd00:...:5ac4:5540” w dzienniku kontrolera).
_IPV6_FULL = re.compile(r"(?<![0-9A-Za-z:.])(?:[0-9A-Fa-f]{1,4}:){3,8}[0-9A-Fa-f]{1,4}(?:/\d{1,3})?(?:%[\w.-]+)?(?![0-9A-Za-z:])")
_IPV6_SHORT = re.compile(r"(?<![0-9A-Za-z:.])(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)?::(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4})*)?"
                         r"(?:/\d{1,3})?(?:%[\w.-]+)?(?![0-9A-Za-z:])")
# Bez numerów wersji w rodzaju „Linux 6.6.87.2-microsoft” (litera przed albo myślnik/litera po).
_IPV4 = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w-]|\.\d)")
_HEX16 = re.compile(r"(?<![0-9A-Za-z])(?:0x)?([0-9A-Fa-f]{16})(?![0-9A-Za-z])")
_ZIGBEE_KEY = re.compile(r"(?<!\d)([1-3][0-9]{19})(?!\d)")
# Końcówka nazwy technicznej urządzenia Zigbee: `zb` + 6 ostatnich cyfr adresu IEEE (config.node_token).
_ZB_TOKEN = re.compile(r"(?<![0-9A-Za-z])zb([0-9a-f]{6})(?![0-9A-Za-z])")
_LOCAL_NAME = re.compile(r"(?<![\w.-])[A-Za-z0-9][A-Za-z0-9-]*\.local\b\.?")
_THREAD_NAME = re.compile(r"\bOpenThread-[0-9A-Fa-f]{4}\b")
_RADIO_HOST = re.compile(r"\bm2s-radio-[0-9A-Fa-f]{6}\b", re.I)
# Nazwa pudełka w ogłoszeniach mDNS i na liście border routerów: „Matter2Supla Radio” + koniec adresu MAC.
_RADIO_NAME = re.compile(r"\b(Matter2Supla Radio )[0-9A-Fa-f]{6}\b")
_SUPLA_SERVER = re.compile(r"\b(?:svr|beta-svr|cloud)\d*\.supla\.org\b", re.I)
_PRIVATE_KEYS = (r"ssid|wifi_?ssid|network[ _]?name|networkname|pan[ _]?id|panid|ext(?:ended)?[ _]?pan[ _]?id|extpanid"
                 r"|hostname|serial[ _]?number|serialnumber|mail|e-?mail")
_PRIVATE_VALUE = re.compile(
    rf"(?<![A-Za-z0-9])((?:{_PRIVATE_KEYS})[\"']?\s*(?:[:=])\s*)(\"(?!\[)(?:[^\"\\]|\\.)+\"|'(?!\[)(?:[^'\\]|\\.)+'|[^\s,;}}\])\"'\[][^\s,;}}\])\"']*)",
    re.I,
)

_VD = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VP = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(digits: str) -> bool:
    """Cyfra kontrolna kodu ręcznego Matter (algorytm Verhoeffa, ostatnia cyfra)."""
    check = 0
    for i, ch in enumerate(reversed(digits)):
        check = _VD[check][_VP[i % 8][int(ch)]]
    return check == 0


def _manual_code(match: re.Match[str]) -> str:
    digits = "".join(g for g in (match.group(1), match.group(3), match.group(4), match.group(5), match.group(6)) if g)
    if len(digits) not in (11, 21) or not verhoeff_valid(digits):
        return match.group(0)
    return CODE_HIDDEN


def _secret_value(match: re.Match[str]) -> str:
    value = match.group(2)
    bare = value.strip("\"'").strip().lower()
    if bare in _NOT_SECRET_WORDS or not bare or bare.startswith("["):
        return match.group(0)
    quote = value[0] if value[0] in "\"'" else ""
    return match.group(1) + quote + HIDDEN + quote


def _base64(match: re.Match[str]) -> str:
    text = match.group(0)
    body = text.rstrip("=")
    looks_random = (any(c.isdigit() for c in body) and any(c.isupper() for c in body)
                    and any(c.islower() for c in body))
    # Ścieżki plików (dużo „/”, mało cyfr) zostają; prawdziwy base64 ma ukośniki rzadko.
    if not looks_random or body.count("/") > len(body) // 12:
        return text
    return "[dane base64 - ukryte]"


def _ipv4(match: re.Match[str]) -> str:
    parts = [int(p) for p in match.groups()]
    if any(p > 255 for p in parts):
        return match.group(0)
    if parts[0] in (0, 127) or parts == [255, 255, 255, 255]:
        return match.group(0)   # pętla zwrotna, „wszystkie adresy” - nic nie mówią o sieci użytkownika
    return f"{parts[0]}.{parts[1]}.x.x"


def _ipv6(match: re.Match[str]) -> str:
    text = match.group(0)
    core = text.split("/")[0].split("%")[0]
    if core in ("::", "::1") or not re.search(r"[0-9A-Fa-f]", core) or len(core) < 4:
        return text
    if "::" not in core and core.count(":") < 3:
        return text
    return "[adres IPv6]"


class Redactor:
    """Ukrywanie dla jednego tekstu (raport, zrzut) albo jednej sesji podglądu na żywo."""

    def __init__(self, anonymize: bool = True, secrets: Iterable[str] = ()) -> None:
        self.anonymize_enabled = anonymize
        self._secrets: set[str] = {s for s in secrets if s and len(s) >= 4}
        self._private: dict[str, str] = {}      # wartość -> znacznik
        self._names: dict[str, str] = {}        # nazwa -> pseudonim
        self._ieee: dict[str, str] = {}         # 16 znaków hex (małe litery) -> pseudonim
        self._counters: dict[str, int] = {}
        self._compiled: tuple[int, Any] | None = None

    # --- poznawanie wartości ---------------------------------------------------------------------------

    def add_secret(self, value: Any) -> None:
        if isinstance(value, str) and len(value.strip()) >= 4:
            self._secrets.add(value.strip())

    def learn(self, value: Any, tag: str) -> None:
        """Wartość prywatna (nie tajna) - zastępowana znacznikiem `[tag]` przy anonimizacji."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str):
            return
        value = value.strip()
        if len(value) >= MIN_PRIVATE_LEN and not value.startswith("[") and value not in self._private:
            self._private[value] = f"[{tag}]"
            self._compiled = None

    def _pseudonym(self, kind: str) -> str:
        self._counters[kind] = self._counters.get(kind, 0) + 1
        return f"[{kind} {self._counters[kind]}]"

    def learn_name(self, value: Any, kind: str = "nazwa") -> None:
        """Nazwa nadana przez użytkownika (kanał, urządzenie, grupa, pilot) - pseudonim z numerem."""
        if not isinstance(value, str):
            return
        value = value.strip()
        if len(value) >= MIN_NAME_LEN and value not in self._names and not value.startswith("["):
            self._names[value] = self._pseudonym(kind)
            self._compiled = None

    def learn_serial(self, value: Any) -> None:
        if isinstance(value, (str, int)) and not isinstance(value, bool) and len(str(value).strip()) >= MIN_PRIVATE_LEN:
            if str(value).strip() not in self._names:
                self._names[str(value).strip()] = self._pseudonym("nr seryjny")
                self._compiled = None

    def ieee_pseudonym(self, value: str) -> str:
        """Stały pseudonim adresu IEEE (EUI-64) - te same urządzenia w całym tekście mają ten sam numer."""
        key = re.sub(r"[^0-9a-f]", "", value.lower())[-16:].rjust(16, "0")
        if key not in self._ieee:
            self._ieee[key] = self._pseudonym("IEEE")
        return self._ieee[key]

    def learn_ieee(self, value: Any) -> None:
        if isinstance(value, str) and len(re.sub(r"[^0-9a-fA-F]", "", value)) == 16:
            self.ieee_pseudonym(value)

    # --- ukrywanie -------------------------------------------------------------------------------------

    def scrub(self, text: str) -> str:
        """Zawsze: sekrety, kody parowania, klucze. Wynik nie zawiera żadnej z tych wartości."""
        text = _ANSI.sub("", text)
        for secret in sorted(self._secrets | set(logs.known_secrets()), key=len, reverse=True):
            text = text.replace(secret, HIDDEN)
        text = _PEM.sub(lambda m: f"[{m.group(1).strip().lower()} PEM - ukryte]", text)
        text = _AUTH_HEADER.sub(lambda m: m.group(1) + HIDDEN, text)
        text = _BEARER.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, text)
        text = _SESSION_COOKIE.sub(lambda m: m.group(1) + HIDDEN, text)
        text = _SECRET_VALUE.sub(_secret_value, text)
        text = _PAIRING_QR.sub(CODE_HIDDEN, text)
        text = _MANUAL_CODE.sub(_manual_code, text)
        text = _HEX_SECRET.sub(lambda m: "[klucz - ukryty]" if len(m.group(1)) == 32 else "[dane - ukryte]", text)
        return _BASE64.sub(_base64, text)

    def _replacements(self) -> Any:
        """Jedno wyrażenie dla wszystkich poznanych wartości (dłuższe najpierw), odświeżane po `learn`."""
        size = len(self._private) + len(self._names)
        if self._compiled is None or self._compiled[0] != size:
            table = {**self._private, **self._names}
            if not table:
                self._compiled = (size, None)
            else:
                values = sorted(table, key=len, reverse=True)
                pattern = re.compile("|".join(
                    (r"(?<!\w)" if v[0].isalnum() or v[0] == "_" else "") + re.escape(v)
                    + (r"(?!\w)" if v[-1].isalnum() or v[-1] == "_" else "") for v in values))
                self._compiled = (size, (pattern, table))
        return self._compiled[1]

    def _anonymize(self, text: str) -> str:
        compiled = self._replacements()
        if compiled is not None:
            pattern, table = compiled
            text = pattern.sub(lambda m: table[m.group(0)], text)
        prints: list[str] = []

        def keep_print(match: re.Match[str]) -> str:
            prints.append(match.group(1) + "[...]")
            return f"\x01{len(prints) - 1}\x01"

        text = _FINGERPRINT.sub(keep_print, text)
        text = _PRIVATE_VALUE.sub(lambda m: m.group(1) + ("\"[ukryte]\"" if m.group(2)[0] == '"' else HIDDEN), text)
        text = _EMAIL.sub("[e-mail]", text)
        text = _SUPLA_SERVER.sub("[serwer SUPLA]", text)
        text = _RADIO_HOST.sub("m2s-radio-xxxxxx", text)
        text = _RADIO_NAME.sub(r"\1xxxxxx", text)
        text = _THREAD_NAME.sub("[sieć Thread]", text)
        text = _LOCAL_NAME.sub("[host].local", text)
        text = _EUI64.sub(lambda m: self.ieee_pseudonym(m.group(1)), text)
        text = _MAC.sub(lambda m: m.group(1) + (m.group(2) + "xx") * 3, text)
        text = _IPV6_FULL.sub(_ipv6, text)
        text = _IPV6_SHORT.sub(_ipv6, text)
        text = _IPV4.sub(_ipv4, text)
        text = _ZIGBEE_KEY.sub(self._zigbee_key, text)
        text = _HEX16.sub(lambda m: self._ieee.get(m.group(1).lower(), "[id]"), text)
        text = _ZB_TOKEN.sub(self._zb_token, text)
        return re.sub("\x01(\\d+)\x01", lambda m: prints[int(m.group(1))], text)

    def _zigbee_key(self, match: re.Match[str]) -> str:
        value = int(match.group(1))
        if ZIGBEE_KEY_BASE <= value < 2 * ZIGBEE_KEY_BASE:
            return self.ieee_pseudonym(f"{value - ZIGBEE_KEY_BASE:016x}")
        return match.group(0)

    def _zb_token(self, match: re.Match[str]) -> str:
        for key, pseudonym in self._ieee.items():
            if key.endswith(match.group(1)):
                return "zb" + pseudonym
        return "zb[id]"

    def text(self, text: str) -> str:
        """Tekst do pokazania, zapisania albo wysłania: zawsze `scrub`, przy anonimizacji także reszta."""
        text = self.scrub(text)
        return self._anonymize(text) if self.anonymize_enabled else text

    def lines(self, lines: Iterable[str]) -> list[str]:
        return [self.text(line) for line in lines]
