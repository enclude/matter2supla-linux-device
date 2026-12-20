// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Konsola szeregowa na żywo (Web Serial) dla płytki podłączonej do komputera: podgląd zapisu, reset płytki (i na /dev
// wejście w tryb wgrywania), wysyłanie poleceń pudełku radiowemu, zapis do pliku, wysłanie zapisu autorom
// (POST /api/diag) i udostępnienie podglądu na żywo (POST /api/live/send, link do podglad.html).
// Nic nie wychodzi z przeglądarki bez kliknięcia „Wyślij do nas” albo „Udostępnij podgląd na żywo”.
// Przeniesione ze strony wgrywania wersji ESP (ten sam autor i licencja), anonimizacja dopasowana do pudełka radiowego.
// Strona /dev korzysta z tego samego kodu przez window.M2sConsole (dev.js).
(function () {
  "use strict";
  const el = (id) => document.getElementById(id);
  const out = el("console-out");
  if (!out) return;
  const MARKER = "=== Matter2Supla Linux: dane diagnostyczne ===";
  const SOURCE = document.body.getAttribute("data-source") || "konsola strony wgrywania";
  const MAX_LINES = 20000; // w pamięci (do pobrania i wysłania)
  const MAX_DOM_LINES = 3000; // widoczne na stronie
  const MAX_SEND_BYTES = 480 * 1024; // limit usługi to 512 KB

  let port = null;
  let portInfo = "";
  let portBaud = 0;
  let reader = null;
  let keepReading = false;
  let loopDone = null;
  let pending = "";
  let pendingTimer = null;
  const lines = [];
  let firstIndex = 0; // numer (od początku sesji strony) wiersza lines[0]; rośnie przy przycinaniu i czyszczeniu
  const listeners = [];
  const history = [];
  let historyPos = 0;
  // Podgląd na żywo: klucz nadawcy (tajny, zostaje w tej karcie), numer następnego wiersza do wysłania.
  const LIVE_PERIOD_MS = 1500;
  const LIVE_MAX_CHUNK = 48 * 1024;
  let liveKey = null;
  let liveNext = 0;
  let liveTimer = null;
  let liveBusy = false;

  function setStatus(text, bad) {
    const s = el("console-status");
    s.textContent = text;
    s.classList.toggle("bad", Boolean(bad));
  }

  function stamp() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    return "[" + p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()) + "] ";
  }

  // Kody kolorów terminala i znaki sterujące (np. binarne ramki Spinel radia ot_rcp) nie nadają się do wyświetlenia.
  function clean(s) {
    return s
      .replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "")
      .replace(/\r/g, "")
      .replace(/[\x00-\x08\x0b-\x1f\x7f]/g, "·");
  }

  function addLine(text) {
    text = R.scrub(text);
    const line = stamp() + text;
    R.learnLine(line);
    lines.push(line);
    if (lines.length > MAX_LINES) {
      firstIndex += lines.length - MAX_LINES;
      lines.splice(0, lines.length - MAX_LINES);
    }
    const stick = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
    out.appendChild(document.createTextNode(line + "\n"));
    while (out.childNodes.length > MAX_DOM_LINES) out.removeChild(out.firstChild);
    if (stick) out.scrollTop = out.scrollHeight;
    for (const fn of listeners) {
      try { fn(text, line); } catch (e) { /* błąd słuchacza nie zatrzymuje konsoli */ }
    }
    updateButtons();
  }

  function flushPending() {
    pendingTimer = null;
    if (pending) {
      addLine(clean(pending));
      pending = "";
    }
  }

  function feed(chunk) {
    pending += chunk;
    const parts = pending.split("\n");
    pending = parts.pop();
    for (const p of parts) addLine(clean(p));
    if (pendingTimer) clearTimeout(pendingTimer);
    // Tekst bez końca wiersza (znak zachęty, dane binarne) pokazujemy po chwili.
    if (pending) pendingTimer = setTimeout(flushPending, pending.length > 400 ? 0 : 500);
  }

  function setDisabled(id, v) {
    const e = el(id);
    if (e) e.disabled = v;
  }

  function updateButtons() {
    const on = port !== null;
    el("console-connect").hidden = on;
    el("console-disconnect").hidden = !on;
    setDisabled("console-reset", !on);
    setDisabled("console-boot", !on);
    setDisabled("console-input", !on);
    setDisabled("console-baud", on);
    for (const b of document.querySelectorAll("[data-cmd]")) b.disabled = !on;
    const empty = lines.length === 0;
    setDisabled("console-clear", empty);
    setDisabled("console-save", empty);
    setDisabled("console-send", empty);
  }

  async function readLoop() {
    const dec = new TextDecoder("utf-8", { fatal: false });
    while (port && port.readable && keepReading) {
      reader = port.readable.getReader();
      try {
        for (;;) {
          const r = await reader.read();
          if (r.done) break;
          if (r.value) feed(dec.decode(r.value, { stream: true }));
        }
      } catch (e) {
        addLine("--- błąd odczytu: " + e.message + " ---");
      } finally {
        try { reader.releaseLock(); } catch (e) { /* już zwolniony */ }
        reader = null;
      }
    }
  }

  async function connect() {
    if (port) return;
    let p;
    try {
      p = await navigator.serial.requestPort();
    } catch (e) {
      return; // okno wyboru portu zamknięte bez wyboru
    }
    const baud = parseInt(el("console-baud").value, 10) || 115200;
    try {
      await p.open({ baudRate: baud, bufferSize: 65536 });
      // Otwarcie portu ustawia linie DTR/RTS; od razu je puszczamy, żeby płytka z mostkiem USB-UART (CH340, CH343,
      // CP210x) nie została w resecie ani nie weszła w tryb wgrywania (DTR+RTS sterują pinami EN i BOOT).
      try { await p.setSignals({ dataTerminalReady: false, requestToSend: false }); } catch (e) { /* port bez linii sterujących */ }
    } catch (e) {
      setStatus("Nie udało się otworzyć portu: " + e.message + ". Czy nie jest otwarty w innym programie albo w okienku wgrywania?", true);
      return;
    }
    port = p;
    keepReading = true;
    portBaud = baud;
    const info = p.getInfo ? p.getInfo() : {};
    portInfo = info.usbVendorId !== undefined
      ? info.usbVendorId.toString(16).padStart(4, "0") + ":" + (info.usbProductId || 0).toString(16).padStart(4, "0")
      : "nieznane";
    addLine("--- połączono (" + baud + " bodów, USB " + portInfo + ") ---");
    setStatus("Połączono. Jeśli nic się nie pojawia, kliknij „Reset płytki”.");
    updateButtons();
    loopDone = readLoop().then(() => { if (port && keepReading) disconnect("port został odłączony"); });
  }

  async function disconnect(why) {
    if (!port) return;
    const p = port;
    keepReading = false;
    port = null;
    try { if (reader) await reader.cancel(); } catch (e) { /* bez znaczenia */ }
    try { if (loopDone) await loopDone; } catch (e) { /* bez znaczenia */ }
    try { await p.close(); } catch (e) { /* już zamknięty */ }
    flushPending();
    addLine("--- rozłączono" + (typeof why === "string" ? ": " + why : "") + " ---");
    setStatus("Rozłączono.");
    updateButtons();
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // Reset jak w esptool: krótki impuls na RTS (przez mostek do EN), DTR zwolnione, żeby płytka nie weszła w tryb wgrywania.
  async function resetBoard() {
    if (!port) return;
    try {
      await port.setSignals({ dataTerminalReady: false, requestToSend: true });
      await sleep(120);
      await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      addLine("--- reset płytki ---");
    } catch (e) {
      setStatus("Reset z przeglądarki nie zadziałał (" + e.message + "). Naciśnij przycisk RESET albo EN na płytce.", true);
    }
  }

  // Tryb wgrywania (tylko /dev): sekwencja „classic reset” esptool - EN w dół, potem BOOT w dół przy puszczonym EN.
  async function bootBoard() {
    if (!port) return;
    try {
      await port.setSignals({ dataTerminalReady: false, requestToSend: true });
      await sleep(100);
      await port.setSignals({ dataTerminalReady: true, requestToSend: false });
      await sleep(50);
      await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      addLine("--- płytka w trybie wgrywania (oczekiwany wiersz „waiting for download”); „Reset płytki” wraca do firmware ---");
    } catch (e) {
      setStatus("Przejście w tryb wgrywania nie zadziałało (" + e.message + "). Przytrzymaj BOOT i naciśnij RESET.", true);
    }
  }

  async function sendCommand(text) {
    if (!port || !port.writable) return false;
    R.learnCommand(text);
    // Pudełko samo wypisuje przyjęte polecenie (z hasłem Wi-Fi zastąpionym gwiazdkami), więc strona go nie powtarza.
    const w = port.writable.getWriter();
    try {
      await w.write(new TextEncoder().encode(text + "\r\n"));
      return true;
    } catch (e) {
      setStatus("Nie udało się wysłać polecenia: " + e.message, true);
      return false;
    } finally {
      w.releaseLock();
    }
  }

  // ---- Ukrywanie danych (redact.js): scrub zawsze przy zapisie wiersza, anonymize przy zaznaczonym „console-anon” ----
  const R = window.M2sRedact.createRedactor();
  const anonymize = R.anonymize;

  function anonOn() {
    const c = el("console-anon");
    return !c || c.checked;
  }

  function logText() {
    const t = lines.join("\n") + "\n";
    return anonOn() ? anonymize(t) : t;
  }

  function saveText(text, prefix) {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = prefix + new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + ".txt";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // Najnowsza część tekstu, która mieści się w limicie usługi (liczone w bajtach UTF-8, cięcie na granicy wiersza).
  function tailBytes(text, max) {
    const enc = new TextEncoder();
    if (enc.encode(text).length <= max) return text;
    let lo = 0, hi = text.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (enc.encode(text.slice(mid)).length > max) lo = mid + 1; else hi = mid;
    }
    const nl = text.indexOf("\n", lo);
    return "[... początek pominięty, zapis za długi ...]\n" + text.slice(nl >= 0 ? nl + 1 : lo);
  }

  function reportHead(source, extra) {
    const note = ((el("console-note") || {}).value || "").trim().slice(0, 500);
    return [
      MARKER,
      "Źródło: " + source,
      "Czas: " + new Date().toISOString(),
      "Port USB: " + (port ? portInfo + ", " + portBaud + " bodów" : "rozłączony"),
      "Anonimizacja: " + (anonOn() ? "tak" : "nie"),
      "Opis: " + (note || "(brak)"),
    ].concat(extra || []).join("\n") + "\n";
  }

  // Wysyła gotowe zgłoszenie (treść z nagłówkiem MARKER) po potwierdzeniu; zwraca numer albo null.
  async function postReport(body, what) {
    const kb = Math.ceil(new TextEncoder().encode(body).length / 1024);
    if (!window.confirm("Wysłać " + what + " (" + kb + " KB) autorom Matter2Supla?" + (anonOn() ? "" : "\n\nAnonimizacja jest wyłączona: zapis pójdzie bez zmian."))) return null;
    setStatus("Wysyłanie...");
    try {
      const r = await fetch("api/diag", { method: "POST", headers: { "Content-Type": "text/plain; charset=utf-8" }, body: body });
      const j = await r.json().catch(() => ({}));
      if (r.status === 201 && j.id) {
        setStatus("Wysłano. Numer zgłoszenia: " + j.id + " - podaj go nam w wiadomości albo w zgłoszeniu na GitHubie.");
        addLine("--- wysłano " + what + ", numer zgłoszenia " + j.id + " ---");
        return j.id;
      }
      setStatus("Nie wysłano: " + (j.error || (r.status === 429 ? "za dużo zgłoszeń, spróbuj za chwilę" : "błąd " + r.status)) + ". Możesz pobrać plik i przesłać go sam.", true);
    } catch (e) {
      setStatus("Nie wysłano (" + e.message + "). Możesz pobrać plik i przesłać go sam.", true);
    }
    return null;
  }

  async function sendLog() {
    const body = reportHead(SOURCE, ["=== Konsola ===", ""]) + tailBytes(logText(), MAX_SEND_BYTES);
    setDisabled("console-send", true);
    try { await postReport(body, "zapis konsoli"); } finally { updateButtons(); }
  }

  // ---- podgląd na żywo ----
  function liveStatus(text, bad) {
    const s = el("live-status");
    s.textContent = text;
    s.classList.toggle("bad", Boolean(bad));
  }

  function liveUi() {
    const on = liveKey !== null;
    el("live-start").hidden = on;
    el("live-stop").hidden = !on;
    if (!on) el("live-link-row").hidden = true;
  }

  function livePost(path, body, keepalive) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "text/plain; charset=utf-8", "X-Live-Key": liveKey }, body: body, keepalive: Boolean(keepalive) });
  }

  // Dosyła wiersze, których serwer jeszcze nie ma (najwyżej jeden fragment na raz); pusty fragment podtrzymuje sesję.
  async function liveTick() {
    if (!liveKey || liveBusy) return;
    liveBusy = true;
    try {
      if (liveNext < firstIndex) liveNext = firstIndex;
      let chunk = "";
      let n = liveNext;
      while (n - firstIndex < lines.length) {
        const line = lines[n - firstIndex] + "\n";
        if (chunk && chunk.length + line.length > LIVE_MAX_CHUNK / 3) break; // znak to najwyżej 3 bajty UTF-8
        chunk += line.length > LIVE_MAX_CHUNK / 3 ? line.slice(0, LIVE_MAX_CHUNK / 3 - 1) + "\n" : line;
        n++;
      }
      const r = await livePost("api/live/send", anonOn() ? anonymize(chunk) : chunk);
      if (!liveKey) return;
      const j = await r.json().catch(() => ({}));
      if (r.ok && j.id) {
        liveNext = n;
        if (el("live-link-row").hidden) {
          el("live-link").value = new URL("podglad.html#" + j.id, location.href).href;
          el("live-link-row").hidden = false;
          liveStatus("Podgląd działa. Wyślij ten link osobie, która ma zobaczyć konsolę; kto ma link, ten widzi zapis (tylko do odczytu).");
        }
      } else if (r.status === 429) {
        // chwilowy limit: spróbujemy przy następnym takcie
      } else {
        liveStop(false);
        liveStatus("Podgląd przerwany: " + (j.error || "błąd " + r.status) + ".", true);
      }
    } catch (e) {
      liveStatus("Brak połączenia z serwerem podglądu (" + e.message + "); ponawiam.", true);
    } finally {
      liveBusy = false;
    }
  }

  function liveStart() {
    if (liveKey) return;
    if (!window.confirm("Udostępnić podgląd tej konsoli na żywo?\n\nZapis (" + (anonOn() ? "z ukrytymi danymi prywatnymi" : "BEZ anonimizacji") + ") będzie co ok. 1,5 s przesyłany na serwer strony i widoczny dla każdego, kto ma link, do zakończenia udostępniania (najwyżej 2 godziny). Serwer trzyma go tylko w pamięci.")) return;
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    liveKey = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    liveNext = firstIndex; // razem z tym, co już jest na ekranie
    liveStatus("Uruchamianie podglądu...");
    liveUi();
    liveTimer = setInterval(liveTick, LIVE_PERIOD_MS);
    liveTick();
  }

  function liveStop(notify) {
    if (!liveKey) return;
    if (notify !== false) livePost("api/live/end", "", true).catch(() => {});
    clearInterval(liveTimer);
    liveTimer = null;
    liveKey = null;
    liveUi();
    liveStatus("Podgląd zakończony.");
  }

  // ---- Wi-Fi pudełka z formularza (bez Improv) ----
  // Hasło trafia tylko do portu szeregowego: nie ma go w historii ani w zapisie (R.addSecret zastępuje je zawsze,
  // a pudełko w echu polecenia i tak pokazuje gwiazdki). Formularz wysyła dane tylko do płytki, która odpowiada jak
  // pudełko radiowe (baner z `status`), tak jak host/lib-radio-box.py.
  const BOX_FIRST = /Matter2Supla (Thread BR|Zigbee RCP) (\S+) \((\S+)\), id ([0-9a-f]{12}), (\S+?)\.local/;
  const BOX_WIFI = /Wi-Fi: (nieustawione|połączone|brak połączenia)\s*([0-9.]*)/;
  const BOX_OWNER = /Właściciel: (tak|brak), okno przejęcia: (-?\d+) s/;
  const BOX_CERT = /Certyfikat TLS \(SHA-256\): ((?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2})/;

  function waitLines(ms, until) {
    return new Promise((resolve) => {
      const got = [];
      let done = false;
      const finish = () => { if (!done) { done = true; listeners.splice(listeners.indexOf(fn), 1); resolve(got); } };
      const fn = (text) => { got.push(text); if (until && until(text)) finish(); };
      listeners.push(fn);
      setTimeout(finish, ms);
    });
  }

  async function boxStatus() {
    const wait = waitLines(3500, (t) => /^API HTTPS:|^Certyfikat TLS:/.test(t));
    await sendCommand("status");
    const found = {};
    for (const t of await wait) {
      let m;
      if ((m = BOX_FIRST.exec(t))) Object.assign(found, { kind: m[1] === "Thread BR" ? "pudełko Thread" : "pudełko Zigbee", version: m[2], chip: m[3], id: m[4], host: m[5] });
      else if ((m = BOX_WIFI.exec(t))) Object.assign(found, { wifi: m[1], ip: m[2] && m[2] !== "0.0.0.0" ? m[2] : "" });
      else if ((m = BOX_OWNER.exec(t))) Object.assign(found, { owner: m[1] === "tak", window: Math.max(0, Number(m[2])) });
      else if ((m = BOX_CERT.exec(t))) found.cert = m[1].toUpperCase();
    }
    return found.id ? found : null;
  }

  function wifiResult(text, bad) {
    const r = el("wifi-result");
    r.textContent = text;
    r.classList.toggle("bad", Boolean(bad));
  }

  function showBox(b) {
    const box = el("wifi-box");
    box.textContent = "";
    const rows = [
      ["Pudełko", b.kind + " " + b.version + ", " + b.chip],
      ["Identyfikator", b.id],
      ["Nazwa w sieci", b.host + ".local"],
      ["Adres", b.ip || "(brak - Wi-Fi " + (b.wifi || "?") + ")"],
      ["Właściciel", b.owner ? "przejęte przez bramkę" : "brak - okno przejęcia: " + (b.window || 0) + " s"],
      ["Odcisk certyfikatu", b.cert || "(brak)"],
    ];
    const dl = document.createElement("dl");
    for (const [k, v] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      dd.textContent = v;
      dl.append(dt, dd);
    }
    box.appendChild(dl);
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = b.owner
      ? "Pudełko ma już właściciela. Bramka znajdzie je pod nowym adresem sama (ten sam certyfikat)."
      : "Teraz w panelu bramki: zakładka „Radia”, „Przejmij” (w ciągu " + Math.max(1, Math.round((b.window || 0) / 60)) + " min, potem „claim-window” w konsoli). Porównaj odcisk w okienku przejęcia z odciskiem powyżej; przy ponownym przejęciu panel poprosi o przepisanie go.";
    box.appendChild(p);
    box.hidden = false;
  }

  async function setWifi(ev) {
    ev.preventDefault();
    if (!port) { wifiResult("Najpierw „Połącz” i wybierz port pudełka (115200 bodów).", true); return; }
    const ssid = el("wifi-ssid").value;
    const pass = el("wifi-pass");
    let line;
    try {
      line = window.M2sRedact.wifiLine(ssid, pass.value);
    } catch (e) {
      wifiResult(e.message, true);
      return;
    }
    if (pass.value) R.addSecret(pass.value);
    pass.value = "";
    el("wifi-set").disabled = true;
    el("wifi-box").hidden = true;
    try {
      wifiResult("Sprawdzanie, czy to pudełko radiowe...");
      if (!(await boxStatus())) {
        wifiResult("Płytka nie odpowiada jak pudełko radiowe (inny firmware, prędkość inna niż 115200 albo port wbudowanego USB) - dane sieci nie zostały wysłane.", true);
        return;
      }
      wifiResult("Łączenie z siecią (do 30 s)...");
      const wait = waitLines(45000, (t) => /Wi-Fi połączone i zapisane|Nie udało się połączyć|^Użycie: wifi|^Niezamknięty cudzysłów/.test(t));
      await sendCommand(line);
      line = "";
      const got = (await wait).join("\n");
      if (/Wi-Fi połączone i zapisane/.test(got)) {
        wifiResult("Wi-Fi połączone i zapisane.");
        await new Promise((r) => setTimeout(r, 1500));
        const b = await boxStatus();
        if (b) showBox(b);
      } else if (/Nie udało się połączyć/.test(got)) {
        wifiResult("Nie udało się połączyć - pudełko zostaje przy poprzednich ustawieniach. Sprawdź nazwę i hasło (wielkość liter) oraz pasmo Wi-Fi (2,4 GHz lub 5 GHz na ESP32-C5).", true);
      } else if (/Użycie: wifi|Niezamknięty/.test(got)) {
        wifiResult("Pudełko odrzuciło polecenie (nazwa 1-32 znaki, hasło 8-64).", true);
      } else {
        wifiResult("Brak odpowiedzi pudełka w 45 s - zajrzyj do zapisu konsoli wyżej.", true);
      }
    } finally {
      el("wifi-set").disabled = false;
    }
  }

  window.M2sConsole = {
    send: sendCommand,
    connected: () => port !== null,
    onLine: (fn) => listeners.push(fn),
    anonymize: (t) => (anonOn() ? anonymize(t) : t),
    anonOn: anonOn,
    reportHead: reportHead,
    tailBytes: tailBytes,
    postReport: postReport,
    saveText: saveText,
    setStatus: setStatus,
    MAX_SEND_BYTES: MAX_SEND_BYTES,
  };

  if (el("live-start")) {
    el("live-start").addEventListener("click", liveStart);
    el("live-stop").addEventListener("click", () => liveStop());
    el("live-copy").addEventListener("click", () => {
      const f = el("live-link");
      f.select();
      (navigator.clipboard ? navigator.clipboard.writeText(f.value) : Promise.reject()).then(() => liveStatus("Link skopiowany."), () => document.execCommand("copy"));
    });
    window.addEventListener("pagehide", () => liveStop());
  }

  if (!("serial" in navigator)) {
    el("console-controls").hidden = true;
    for (const id of ["live-controls", "send-controls", "wifi-card"]) if (el(id)) el(id).hidden = true;
    setStatus("Ta przeglądarka nie ma dostępu do portu szeregowego. Otwórz stronę w Chrome albo Edge na komputerze.", true);
    return;
  }
  el("console-connect").addEventListener("click", connect);
  el("console-disconnect").addEventListener("click", () => disconnect());
  el("console-reset").addEventListener("click", resetBoard);
  if (el("console-boot")) el("console-boot").addEventListener("click", bootBoard);
  el("console-clear").addEventListener("click", () => { firstIndex += lines.length; lines.length = 0; out.textContent = ""; updateButtons(); });
  el("console-save").addEventListener("click", () => saveText(logText(), "matter2supla-konsola-"));
  if (el("console-send")) el("console-send").addEventListener("click", sendLog);
  if (el("wifi-form")) el("wifi-form").addEventListener("submit", setWifi);
  el("console-input").addEventListener("keydown", (ev) => {
    const input = ev.target;
    if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {
      if (!history.length) return;
      ev.preventDefault();
      historyPos = Math.max(0, Math.min(history.length, historyPos + (ev.key === "ArrowUp" ? -1 : 1)));
      input.value = history[historyPos] || "";
      return;
    }
    if (ev.key !== "Enter") return;
    ev.preventDefault();
    const cmd = input.value;
    // Polecenia z hasłem nie trafiają do historii.
    if (cmd.trim() && !/^\s*wifi\s/.test(cmd) && history[history.length - 1] !== cmd) history.push(cmd);
    historyPos = history.length;
    sendCommand(cmd);
    input.value = "";
  });
  for (const b of document.querySelectorAll("[data-cmd]")) {
    b.addEventListener("click", () => sendCommand(b.getAttribute("data-cmd")));
  }
  // Port może być otwarty tylko w jednym miejscu: przed wgrywaniem z tej strony (np. /dev) zwalniamy go.
  for (const b of document.querySelectorAll("esp-web-install-button")) b.addEventListener("click", () => disconnect("port potrzebny do wgrywania"), true);
  navigator.serial.addEventListener("disconnect", (ev) => { if (port && ev.target === port) disconnect("płytka odłączona"); });
  window.addEventListener("pagehide", () => disconnect());
  updateButtons();
})();
