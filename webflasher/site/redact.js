// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Ukrywanie danych w zapisie konsoli (console.js) - osobny plik, żeby dało się go sprawdzić testem bez przeglądarki
// (webflasher/test/redact-test.js, `node webflasher/test/redact-test.js`).
//
// Dwa poziomy:
//  - scrub(line) - ZAWSZE, zanim wiersz trafi do pamięci strony (ekran, plik, zgłoszenie, podgląd na żywo), niezależnie
//    od pola „ukryj dane prywatne”: hasło Wi-Fi (z formularza i z wpisanego polecenia `wifi`), argumenty polecenia
//    `wifi` w echu, klucz sieci Thread, PSKc i dataset w postaci szesnastkowej. Te wartości nigdy nie wychodzą
//    z przeglądarki.
//  - anonymize(text) - gdy zaznaczone „ukryj dane prywatne”: nazwy sieci, identyfikatory, adresy, skrót odcisku.
(function (root) {
  "use strict";

  const VALUE_LINES = [
    [/(wifi:connected with )(.+?)(?=, aid = \d)/, "[sieć Wi-Fi]"], // ESP-IDF po połączeniu z siecią
    [/(Thread: rola \S+, sieć )(?!\(brak\))(.+?)(?=, kanał \d)/, "[sieć Thread]"], // status pudełka
    [/((?:^|\] |> )Network Name: )(.+)$/, "[sieć Thread]"], // ot dataset active
    [/(\bid )([0-9a-f]{12})(?![0-9a-f])/, "[id]"], // baner i status pudełka (adres MAC)
  ];
  const MASK = "********";

  function escapeRe(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  // Argumenty w cudzysłowach jak w konsoli pudełka (\" i \\ wewnątrz).
  function quotedArgs(s) {
    const out = [];
    const re = /"((?:[^"\\]|\\.)*)"|(\S+)/g;
    let m;
    while ((m = re.exec(s))) out.push(m[1] !== undefined ? m[1].replace(/\\(.)/g, "$1") : m[2]);
    return out;
  }

  // Wiersz polecenia `wifi` dla konsoli pudełka - te same zasady co host/lib-radio-box.py (wifi_line) i serial.c:
  // nazwa 1-32 bajty, hasło puste (sieć otwarta) albo 8-64 bajty, bez znaków sterujących, \ i " poprzedzone \.
  function wifiLine(ssid, password) {
    const enc = new TextEncoder();
    const quote = (t) => '"' + t.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
    if (!ssid || enc.encode(ssid).length > 32) throw new Error("nazwa sieci Wi-Fi: 1-32 bajty");
    if (password && (enc.encode(password).length < 8 || enc.encode(password).length > 64)) throw new Error("hasło Wi-Fi: 8-64 znaki (albo puste dla sieci otwartej)");
    if (/[\x00-\x1f\x7f]/.test(ssid + password)) throw new Error("nazwa albo hasło sieci zawiera znaki sterujące");
    const line = "wifi " + quote(ssid) + (password ? " " + quote(password) : "");
    if (enc.encode(line).length > 250) throw new Error("nazwa i hasło sieci są za długie dla konsoli pudełka");
    return line;
  }

  function createRedactor() {
    const learned = new Set(); // prywatne (nie tajne) wartości rozpoznane od otwarcia strony
    const secrets = new Set(); // hasła - zastępowane zawsze

    function learn(s) {
      s = (s || "").trim();
      if (s.length >= 3 && s.charAt(0) !== "[") learned.add(s);
    }

    function addSecret(s) {
      if (s && s.length >= 1) secrets.add(s);
    }

    function learnLine(line) {
      for (const [re] of VALUE_LINES) {
        const m = re.exec(line);
        if (m) learn(m[2]);
      }
    }

    // Polecenie wpisane w polu konsoli albo wysłane formularzem: hasło do tajnych, nazwy do prywatnych.
    function learnCommand(cmd) {
      const a = quotedArgs((cmd || "").trim());
      if (a[0] === "wifi") {
        learn(a[1]);
        if (a.length > 2) addSecret(a[2]);
      }
      if (a[0] === "ot" && (a[1] === "networkkey" || a[1] === "pskc")) a.slice(2).forEach(addSecret);
      if (a[0] === "ot" && a[1] === "networkname") a.slice(2).forEach(learn);
    }

    // Zawsze: hasła, argumenty `wifi` w echu (starszy firmware mógłby je powtórzyć), klucze i dataset sieci Thread.
    function scrub(line) {
      Array.from(secrets).sort((a, b) => b.length - a.length).forEach((s) => { line = line.split(s).join(MASK); });
      return line
        .replace(/(\bwifi\s+"(?:[^"\\]|\\.)*"\s+)"(?:[^"\\]|\\.)*"/g, '$1"' + MASK + '"')
        .replace(/\b(Network Key|PSKc|Active Timestamp TLVs?|networkkey|pskc)(:?\s+)[0-9a-f]{32}\b/gi, "$1$2[klucz sieci - ukryty]")
        // Sam ciąg 32 znaków w wierszu (odpowiedź `ot networkkey`, `ot pskc`) i dataset w postaci szesnastkowej.
        .replace(/^((?:\[[0-9:]+\] )?(?:> )?)[0-9a-f]{32}\s*$/i, "$1[klucz sieci - ukryty]")
        .replace(/\b[0-9a-f]{64,}\b/gi, "[dataset - ukryty]");
    }

    function anonymize(text) {
      text = text.split("\n").map((line) => {
        for (const [re, tag] of VALUE_LINES) line = line.replace(re, (m, pre, val) => (val ? pre + tag : m));
        return line;
      }).join("\n");
      Array.from(learned).sort((a, b) => b.length - a.length).forEach((s) => { text = text.replace(new RegExp(escapeRe(s), "g"), "[ukryte]"); });
      // Odcisk certyfikatu TLS pudełka: nie jest tajny (zna go każdy w sieci lokalnej), ale identyfikuje pudełko;
      // zostają 4 pierwsze bajty - wystarczą do porównania z panelem bramki. Skrócony odcisk czeka pod znacznikiem,
      // żeby wzorzec adresów IPv6 niżej go nie zmienił.
      const prints = [];
      text = text.replace(/\b((?:[0-9A-F]{2}:){4})(?:[0-9A-F]{2}:){27}[0-9A-F]{2}\b/g, (m, pre) => "\u0001" + (prints.push(pre + "[...]") - 1) + "\u0001");
      return text
        .replace(/(\bwifi\s+)"(?:[^"\\]|\\.)*"(\s+"(?:[^"\\]|\\.)*")?/g, (m, pre, pass) => pre + '"[ukryte]"' + (pass ? ' "[ukryte]"' : ""))
        .replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, "[e-mail]")
        // nazwa hosta pudełka: końcówka adresu MAC
        .replace(/\bm2s-radio-[0-9a-f]{6}\b/gi, "m2s-radio-xxxxxx")
        // adres MAC: zostają trzy pierwsze bajty (producent układu)
        .replace(/\b((?:[0-9a-f]{2}[:-]){3})(?:[0-9a-f]{2}[:-]){2}[0-9a-f]{2}\b/gi, "$1xx:xx:xx")
        // adresy IPv6 (pełne i skrócone z „::”), także prefiksy OMR i mesh-local
        .replace(/\b(?:[0-9a-f]{0,4}:){3,7}[0-9a-f]{1,4}(?:\/\d{1,3})?(?:%\w+)?/gi, "[adres IPv6]")
        .replace(/(?<![\w:])[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}:)*[0-9a-f]{0,4}(?:\/\d{1,3})?/gi, (m) => (m.length > 3 && /\d/.test(m) ? "[adres IPv6]" : m))
        // adres IPv4: zostają dwie pierwsze liczby (sieć domowa czy publiczna)
        .replace(/\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b/g, "$1.x.x")
        // pozostałe długie ciągi szesnastkowe; skrót pliku ELF zostaje
        .replace(/(?<!(?:SHA256:|ELF) *)\b[0-9a-f]{32,}\b/gi, (m) => (m.length === 32 ? "[klucz]" : "[dane]"))
        // 16 znaków: rozszerzony PAN ID, adresy rozszerzone 802.15.4
        .replace(/\b(0x)?[0-9a-f]{16}\b/gi, "[id]")
        .replace(/OpenThread-[0-9a-f]{4}/gi, "[sieć Thread]")
        .replace(/\u0001(\d+)\u0001/g, (m, i) => prints[Number(i)] || "");
    }

    return { learnLine: learnLine, learnCommand: learnCommand, addSecret: addSecret, scrub: scrub, anonymize: anonymize };
  }

  const api = { createRedactor: createRedactor, wifiLine: wifiLine, quotedArgs: quotedArgs, MASK: MASK };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.M2sRedact = api;
})(typeof window !== "undefined" ? window : this);
