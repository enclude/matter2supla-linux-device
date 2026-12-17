// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Test ukrywania danych w konsoli strony wgrywania (site/redact.js): hasło Wi-Fi i klucze sieci Thread nie mogą
// przejść do zapisu nawet przy wyłączonej anonimizacji. Uruchomienie: node webflasher/test/redact-test.js
"use strict";
const assert = require("assert");
const path = require("path");
const { createRedactor, wifiLine, quotedArgs } = require(path.join(__dirname, "..", "site", "redact.js"));

let n = 0;
const t = (name, fn) => { fn(); n++; console.log("ok - " + name); };

const PASS = 'tajne "has\\ło" 123';
const SSID = "Moja Sieć";

t("wifiLine: cudzysłowy i ukośniki jak w lib-radio-box.py", () => {
  assert.strictEqual(wifiLine("a\"b\\c", "12345678"), 'wifi "a\\"b\\\\c" "12345678"');
  assert.strictEqual(wifiLine("open", ""), 'wifi "open"');
  assert.deepStrictEqual(quotedArgs(wifiLine(SSID, PASS)), ["wifi", SSID, PASS]);
});

t("wifiLine: odrzuca złe dane", () => {
  assert.throws(() => wifiLine("", "12345678"));
  assert.throws(() => wifiLine("x".repeat(33), "12345678"));
  assert.throws(() => wifiLine("ok", "short"));
  assert.throws(() => wifiLine("ok", "x".repeat(65)));
  assert.throws(() => wifiLine("ok\n", "12345678"));
});

t("hasło z formularza nie przechodzi przez scrub (bez anonimizacji)", () => {
  const r = createRedactor();
  r.addSecret(PASS);
  r.learnCommand(wifiLine(SSID, PASS));
  const lines = [
    "> wifi \"...\" \"********\"",
    "echo " + wifiLine(SSID, PASS),          // starszy firmware z pełnym echem
    "błąd: " + PASS + " odrzucone",          // hasło w dowolnym miejscu wiersza
    "wifi \"" + SSID + "\" \"inne-haslo-9\"", // polecenie z innym hasłem, którego strona nie zna
  ].map(r.scrub);
  for (const l of lines) {
    assert.ok(!l.includes(PASS), l);
    assert.ok(!l.includes("inne-haslo-9"), l);
  }
});

t("polecenie wifi wpisane ręcznie: hasło zapamiętane jako tajne", () => {
  const r = createRedactor();
  r.learnCommand('wifi "Dom" "ręczne-hasło-1"');
  assert.ok(!r.scrub("x ręczne-hasło-1 y").includes("ręczne-hasło-1"));
});

t("klucz sieci Thread, PSKc i dataset zawsze ukryte", () => {
  const r = createRedactor();
  const key = "00112233445566778899aabbccddeeff";
  const ds = "0e080000000000010000000300000f35060004001fffe00208dead00beef00cafe0708fdde" + key;
  for (const l of ["Network Key: " + key, "PSKc: " + key, "[10:00:00] " + key, "> " + key, ds, "[10:00:01] " + ds]) {
    const out = r.scrub(l);
    assert.ok(!out.includes(key), out);
  }
});

t("scrub nie psuje zwykłych wierszy", () => {
  const r = createRedactor();
  for (const l of ["Wi-Fi połączone i zapisane", "Certyfikat TLS (SHA-256): AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89",
                   "Thread: rola leader, sieć X, kanał 15", "ELF file SHA256: 0123456789abcdef"]) {
    assert.strictEqual(r.scrub(l), l);
  }
});

t("anonimizacja: nazwa sieci, adresy, skrócony odcisk", () => {
  const r = createRedactor();
  const raw = "I (1) wifi:connected with " + SSID + ", aid = 1\nWi-Fi: połączone 192.168.1.57, RSSI -60\n" +
    "Certyfikat TLS (SHA-256): AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89\n" +
    "mac 24:0a:c4:12:34:56 fe80::1234:5678:9abc:def0";
  raw.split("\n").forEach(r.learnLine);
  const out = r.anonymize(raw);
  assert.ok(!out.includes(SSID) && !out.includes("1.57") && !out.includes("12:34:56") && !out.includes("9abc"), out);
  assert.ok(out.includes("AB:CD:EF:01:[...]"), out);
});

console.log(n + " testów, 0 błędów");
