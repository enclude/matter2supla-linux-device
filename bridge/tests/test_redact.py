# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ukrywanie danych w tekstach strony /dev (redact.py): sekrety znikają zawsze, dane prywatne przy anonimizacji.

Wiersze wzorowane na prawdziwych dziennikach łącznika, kontrolera matterjs-server, zigpy i OTBR - wartości
są zmyślone (adresy z zakresów dokumentacyjnych, klucze losowe)."""

from __future__ import annotations

import pytest

from m2s_bridge import logs
from m2s_bridge.redact import CODE_HIDDEN, Redactor, verhoeff_valid

NETWORK_KEY = "00112233445566778899aabbccddeeff"
PSKC = "3aa55f91ca47d1e4e71a08cb35e91591"
DATASET = ("0e080000000000010000000300000f35060004001fffe00208dead00beef00cafe0708fdabcdef12340000"
           "051000112233445566778899aabbccddeeff030f4f70656e5468726561642d3132333401021234")
GUID = "A1B2C3D4E5F60718293A4B5C6D7E8F90"
AUTHKEY = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
WIFI_PASSWORD = "Tajne-Haslo-WiFi-2026"
PANEL_PASSWORD = "haslo-panelu-123"
PUSHOVER = "azGDORePK8gMaC0QOYAMyEEuzJnyUi"
BOX_TOKEN = "4f6c1d2e9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b"
QR_CODE = "MT:Y.K9042C00KA0648G00"
MANUAL = "34970112332"        # przykładowy kod ręczny z dokumentacji Matter (cyfra kontrolna zgodna)
FABRIC_KEY_B64 = "q83vEjRWeJCrze8SNFZ4kKvN7xI0VniQq83vEjRWeJA="
PRIVATE_PEM = ("-----BEGIN EC PRIVATE KEY-----\nMHcCAQEEIBkg4LVWM9nuwNSk3yByxZpYRTBnVJk5wf8vFq3qY+lYoAoGCCqGSM49\n"
               "AwEHoUQDQgAE7VRFMbvSw7fNsgcGcAxdBb1Y6uZ6AeRCcqsHWHqoZu4jZuSj1Ex6\n-----END EC PRIVATE KEY-----")

SECRETS = [NETWORK_KEY, PSKC, DATASET, GUID, AUTHKEY, WIFI_PASSWORD, PANEL_PASSWORD, PUSHOVER, BOX_TOKEN, QR_CODE,
           MANUAL, FABRIC_KEY_B64, "MHcCAQEEIBkg4LVWM9nuwNSk3yByxZpYRTBnVJk5wf8vFq3qY+lYoAoGCCqGSM49", "20202021"]

SSID = "Dom-Kowalskich"
SUPLA_SERVER = "svr77.supla.org"
SUPLA_MAIL = "jan.kowalski@example.com"
HOSTNAME = "malinka-salon"
THREAD_NAME = "MojaSiecThread"
IEEE = "00:12:4b:00:1c:a1:b2:c3"
ZIGBEE_NODE = str((1 << 64) + 0x00124B001CA1B2C3)   # klucz węzła Zigbee w łączniku (config.zigbee_key)
SERIAL = "SN-2391A7X0042"
CAPTION = "Lampa w salonie"

LOG = f"""2026-12-17 21:10:01,123 INFO m2s_bridge.runner: połączono z matter-server (matterjs 0.15, schemat 11), węzłów: 4
2026-12-17 21:10:01,200 INFO m2s_bridge.web: panel WWW: https://192.0.2.159:8099 (http:// z sieci przekierowuje na https://)
2026-12-17 21:10:02,001 INFO m2s_bridge.manager: sieć Wi-Fi {SSID}: zapisano, password={WIFI_PASSWORD}
2026-12-17 21:10:02,050 DEBUG m2s_bridge.radios: pudełko m2s-radio-a1b2c3 (fd12:3456:789a:1::5, 192.0.2.77) Authorization: Bearer {BOX_TOKEN}
2026-12-17 21:10:03,000 INFO m2s_bridge.manager: wysyłam dataset {DATASET} do kontrolera
2026-12-17 21:10:03,100 INFO otbr: Network Key: {NETWORK_KEY}
2026-12-17 21:10:03,101 INFO otbr: PSKc: {PSKC}
2026-12-17 21:10:03,102 INFO otbr: Network Name: {THREAD_NAME}
2026-12-17 21:10:03,103 INFO otbr: Ext PAN ID: dead00beef00cafe, PAN ID: 0x1234, OpenThread-1a2b
2026-12-17 21:10:04,000 INFO supla: zarejestrowano GUID={GUID} AUTHKEY {AUTHKEY} na {SUPLA_SERVER} ({SUPLA_MAIL})
2026-12-17 21:10:05,000 INFO matter: commissioning with code {QR_CODE} (manual {MANUAL[:4]}-{MANUAL[4:7]}-{MANUAL[7:]}) passcode: 20202021
2026-12-17 21:10:05,500 INFO matter: commission_with_code {{"code": "{MANUAL}", "network_only": false}}
2026-12-17 21:10:06,000 INFO notify: klucze {{'token': '{PUSHOVER}', 'user': 'u0123456789abcdefghijABCDEFGH'}}
2026-12-17 21:10:06,500 INFO matter: fabric ipk: {FABRIC_KEY_B64}
2026-12-17 21:10:06,800 WARN PeerConnection @1:9 udp://[fd1c:9680:4a73:1:d4a:14d3:ad8b:5ac4]:5540 error: send ENETUNREACH fd1c:9680:4a73:1:d4a:14d3:ad8b:5ac4:5540 i fd1c:9680:4a73:1::5:5540
2026-12-17 21:10:07,000 INFO zigpy: Device {IEEE} (0x1a2b) joined the network, MAC b8:27:eb:12:34:56
2026-12-17 21:10:07,100 INFO m2s_bridge.zigbee: węzeł {ZIGBEE_NODE} i zigbee-00124b001ca1b2c3.json, kanał zbek_5_zba1b2c3, inny zbeeeeee, border router "Matter2Supla Radio fb6d04"
2026-12-17 21:10:08,000 INFO m2s_bridge.web: panel: logowanie z fe80::1c2d:3e4f:5a6b:7c8d%eth0 i {HOSTNAME}.local, cookie m2s_session=abcDEF123456789xyz
2026-12-17 21:10:09,000 INFO m2s_bridge.manager: węzeł 5: nr seryjny {SERIAL}, kanał 3 „{CAPTION}”
2026-12-17 21:10:09,500 WARNING m2s_bridge.tls: klucz:
{PRIVATE_PEM}
2026-12-17 21:10:10,000 INFO m2s_bridge.web: login {PANEL_PASSWORD} odcisk AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89
"""


@pytest.fixture
def redactor_secrets(monkeypatch):
    monkeypatch.setattr(logs, "_secrets", set())
    logs.add_secret(WIFI_PASSWORD)
    logs.add_secret(PUSHOVER)
    logs.add_secret(BOX_TOKEN)


def make(anonymize: bool) -> Redactor:
    r = Redactor(anonymize, secrets=[PANEL_PASSWORD])
    if anonymize:
        r.learn(SSID, "sieć Wi-Fi")
        r.learn(SUPLA_SERVER, "serwer SUPLA")
        r.learn(SUPLA_MAIL, "e-mail")
        r.learn(HOSTNAME, "host")
        r.learn(THREAD_NAME, "sieć Thread")
        r.learn_ieee(IEEE)
        r.learn_serial(SERIAL)
        r.learn_name(CAPTION)
    return r


@pytest.mark.parametrize("anonymize", [True, False])
def test_secrets_never_appear(redactor_secrets, anonymize):
    out = make(anonymize).text(LOG)
    for secret in SECRETS:
        assert secret not in out, secret
    # niczego nie ucina: wszystkie wiersze dziennika są na miejscu
    assert out.count("\n") >= LOG.count("\n") - 3
    assert "Network Key: [ukryte]" in out or "Network Key: [klucz - ukryty]" in out
    assert CODE_HIDDEN in out
    assert "Authorization: Bearer [ukryte]" in out
    assert "m2s_session=[ukryte]" in out
    assert "[ec private key PEM - ukryte]" in out
    assert "]]" not in out.replace("[[adres IPv6]]", "")   # wartość już ukryta nie jest ukrywana drugi raz


def test_without_anonymization_private_data_stays(redactor_secrets):
    out = make(False).text(LOG)
    for value in (SSID, SUPLA_SERVER, SUPLA_MAIL, HOSTNAME, THREAD_NAME, IEEE, SERIAL, CAPTION, "192.0.2.159"):
        assert value in out, value


def test_anonymization_hides_private_data(redactor_secrets):
    out = make(True).text(LOG)
    for value in (SSID, SUPLA_SERVER, SUPLA_MAIL, HOSTNAME, THREAD_NAME, IEEE, SERIAL, CAPTION, "192.0.2.159",
                  "192.0.2.77", "fd12:3456:789a:1::5", "fd1c:9680", "ad8b:5ac4", "fe80::1c2d", "dead00beef00cafe", "00124b001ca1b2c3",
                  ZIGBEE_NODE, "a1b2c3", "fb6d04", "b8:27:eb:12:34:56", "m2s-radio-a1b2c3", "OpenThread-1a2b", "0x1234",
                  "AB:CD:EF:01:23:45:67:89:AB"):
        assert value not in out, value
    assert "192.0.x.x" in out                    # zostaje informacja, że to adres w sieci (dwie pierwsze liczby)
    assert "b8:27:eb:xx:xx:xx" in out            # producent karty sieciowej
    assert "AB:CD:EF:01:[...]" in out            # 4 bajty odcisku
    assert "[sieć Wi-Fi]" in out and "[serwer SUPLA]" in out and "[e-mail]" in out
    # ten sam adres IEEE w trzech postaciach ma jeden pseudonim
    # (także końcówka nazwy technicznej `zb` + 6 cyfr adresu)
    assert out.count("[IEEE 1]") == 4 and "[IEEE 2]" not in out
    assert "zbek_5_zb[IEEE 1]" in out and "inny zb[id]" in out and "Matter2Supla Radio xxxxxx" in out
    assert "[nazwa 1]" in out and "[nr seryjny 1]" in out
    # zwykłe treści zostają
    assert "połączono z matter-server" in out and "węzłów: 4" in out and "kanał 3" in out
    assert "2026-12-17 21:10:01,123" in out and "127.0.0.1" in make(True).text("http://127.0.0.1:5580/ws")


def test_scrub_keeps_ordinary_text():
    r = Redactor(False)
    text = ("password_set: true, token_rejected: brak, wifi_credentials_set: false, czas 12:34:56, "
            "wersja 0.5.1, jądro Linux 6.6.87.2-microsoft-standard-WSL2, ścieżka /usr/local/lib/python3.12/site-packages/zigpy/application.py, węzeł 12")
    assert r.text(text) == text
    assert Redactor(True).text(text) == text   # anonimizacja też nie psuje czasu, wersji ani ścieżek


def test_manual_code_needs_check_digit():
    assert verhoeff_valid(MANUAL)
    r = Redactor(False)
    assert r.text("kod 3497-011-2332") == f"kod {CODE_HIDDEN}"
    assert r.text("kod 3497 011 2332") == f"kod {CODE_HIDDEN}"
    assert r.text("liczba 34970112333") == "liczba 34970112333"   # zła cyfra kontrolna - zwykła liczba


def test_key_value_secrets_in_json_and_repr():
    r = Redactor(False)
    out = r.text('{"ssid": "x", "password": "abc12345", "credentials": "pass word"} '
                 "{'auth_key': 'zzz-top'} network_key=00ff00ff")
    assert "abc12345" not in out and "pass word" not in out and "zzz-top" not in out and "00ff00ff" not in out
    assert '"password": "[ukryte]"' in out


def test_learned_name_matches_whole_words_only():
    r = Redactor(True)
    r.learn_name("Salon")
    assert r.text("Salon i Salonik") == "[nazwa 1] i Salonik"


def test_short_values_are_not_learned():
    r = Redactor(True)
    r.learn("TV", "nazwa")
    r.learn_name("abc")
    assert r.text("TV abc") == "TV abc"
