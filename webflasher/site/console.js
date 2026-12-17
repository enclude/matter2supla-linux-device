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
    const line = stamp() + text;
    learnLine(line);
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
    learnCommand(text);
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

  // ---- Anonimizacja (pole „console-anon”): plik, zgłoszenie i podgląd na żywo ----
  // Strona nie zna danych pudełka, więc prywatne wartości wycina ze znanych wierszy (formaty z radio-firmware/thread-br,
  // ESP-IDF i OpenThread CLI) oraz z poleceń wpisanych w polu konsoli; każda rozpoznana wartość jest potem zastępowana
  // w całym zapisie. Potem wzorce ogólne: klucze i datasety (długie ciągi szesnastkowe), identyfikatory, adresy.
  // Pudełko nie wypisuje hasła Wi-Fi ani tokenu właściciela; klucz sieci Thread tylko na polecenie (`ot networkkey`,
  // `ot dataset active`) - te wartości łapią wzorce ciągów szesnastkowych.
  const VALUE_LINES = [
    [/(wifi:connected with )(.+?)(?=, aid = \d)/, "[sieć Wi-Fi]"], // ESP-IDF po połączeniu z siecią
    [/(Thread: rola \S+, sieć )(?!\(brak\))(.+?)(?=, kanał \d)/, "[sieć Thread]"], // status pudełka
    [/((?:^|\] |> )Network Name: )(.+)$/, "[sieć Thread]"], // ot dataset active
    [/(\bid )([0-9a-f]{12})(?![0-9a-f])/, "[id]"], // baner i status pudełka (adres MAC)
  ];
  const learned = new Set(); // wartości rozpoznane od otwarcia strony (zostają po „Wyczyść”)

  function learn(s) {
    s = (s || "").trim();
    if (s.length >= 3 && s.charAt(0) !== "[") learned.add(s);
  }

  function learnLine(line) {
    for (const [re] of VALUE_LINES) {
      const m = re.exec(line);
      if (m) learn(m[2]);
    }
  }

  // Argumenty w cudzysłowach jak w konsoli pudełka (\" i \\ wewnątrz).
  function quotedArgs(s) {
    const outArgs = [];
    const re = /"((?:[^"\\]|\\.)*)"|(\S+)/g;
    let m;
    while ((m = re.exec(s))) outArgs.push(m[1] !== undefined ? m[1].replace(/\\(.)/g, "$1") : m[2]);
    return outArgs;
  }

  function learnCommand(cmd) {
    const a = quotedArgs(cmd.trim());
    if (a[0] === "wifi") a.slice(1).forEach(learn); // nazwa sieci i hasło
    if (a[0] === "ot" && (a[1] === "networkkey" || a[1] === "pskc" || a[1] === "networkname")) a.slice(2).forEach(learn);
  }

  function escapeRe(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function anonymize(text) {
    text = text.split("\n").map((line) => {
      for (const [re, tag] of VALUE_LINES) line = line.replace(re, (m, pre, val) => (val ? pre + tag : m));
      return line;
    }).join("\n");
    Array.from(learned).sort((a, b) => b.length - a.length).forEach((s) => { text = text.replace(new RegExp(escapeRe(s), "g"), "[ukryte]"); });
    // Odcisk certyfikatu TLS pudełka: nie jest tajny (zna go każdy w sieci lokalnej), ale identyfikuje pudełko;
    // zostają 4 pierwsze bajty - wystarczą do porównania z panelem bramki. Skrócony odcisk czeka pod znacznikiem,
    // żeby nie wziął go za adres IPv6 wzorzec niżej.
    const prints = [];
    text = text.replace(/\b((?:[0-9A-F]{2}:){4})(?:[0-9A-F]{2}:){27}[0-9A-F]{2}\b/g, (m, pre) => "\u0001" + (prints.push(pre + "[...]") - 1) + "\u0001");
    return text
      // Echo polecenia wifi (pudełko i tak zastępuje je kropkami i gwiazdkami) - na wypadek starszego firmware.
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
      // klucz sieci Thread i PSKc (32 znaki), dataset TLV i inne długie ciągi; skrót pliku ELF zostaje
      .replace(/(?<!(?:SHA256:|ELF) *)\b[0-9a-f]{32,}\b/gi, (m) => (m.length === 32 ? "[klucz]" : "[dane]"))
      // 16 znaków: rozszerzony PAN ID, adresy rozszerzone 802.15.4
      .replace(/\b(0x)?[0-9a-f]{16}\b/gi, "[id]")
      .replace(/OpenThread-[0-9a-f]{4}/gi, "[sieć Thread]")
      .replace(/\u0001(\d+)\u0001/g, (m, i) => prints[Number(i)] || "");
  }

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
    for (const id of ["live-controls", "send-controls"]) if (el(id)) el(id).hidden = true;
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
