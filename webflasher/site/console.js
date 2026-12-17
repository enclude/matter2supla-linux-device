// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Konsola szeregowa na żywo (Web Serial): podgląd tego, co wypisuje płytka, reset liniami RTS/DTR, wysyłanie
// poleceń (pudełko radiowe), zapis do pliku z opcjonalnym ukryciem kluczy i adresów. Wszystko zostaje
// w przeglądarce - strona niczego nie wysyła na serwer.
(function () {
  "use strict";
  const el = (id) => document.getElementById(id);
  const out = el("console-out");
  if (!out) return;
  const MAX_LINES = 20000; // w pamięci (do zapisu w pliku)
  const MAX_DOM_LINES = 3000; // widoczne na stronie

  let port = null;
  let reader = null;
  let keepReading = false;
  let loopDone = null;
  let pending = "";
  let pendingTimer = null;
  const lines = [];
  const history = [];
  let historyPos = 0;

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

  // Kody kolorów terminala i znaki sterujące (np. binarne ramki radia ot_rcp) nie nadają się do wyświetlenia.
  function clean(s) {
    return s
      .replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "")
      .replace(/\r/g, "")
      .replace(/[\x00-\x08\x0b-\x1f\x7f]/g, "·");
  }

  function addLine(text) {
    const line = stamp() + text;
    lines.push(line);
    if (lines.length > MAX_LINES) lines.splice(0, lines.length - MAX_LINES);
    const stick = out.scrollHeight - out.scrollTop - out.clientHeight < 40;
    out.appendChild(document.createTextNode(line + "\n"));
    while (out.childNodes.length > MAX_DOM_LINES) out.removeChild(out.firstChild);
    if (stick) out.scrollTop = out.scrollHeight;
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

  function updateButtons() {
    const on = port !== null;
    el("console-connect").hidden = on;
    el("console-disconnect").hidden = !on;
    el("console-reset").disabled = !on;
    el("console-input").disabled = !on;
    el("console-baud").disabled = on;
    for (const b of document.querySelectorAll("[data-cmd]")) b.disabled = !on;
    const empty = lines.length === 0;
    el("console-clear").disabled = empty;
    el("console-save").disabled = empty;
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
      // Otwarcie portu ustawia linie DTR/RTS; puszczamy je, żeby płytka nie została w resecie ani w trybie wgrywania.
      try { await p.setSignals({ dataTerminalReady: false, requestToSend: false }); } catch (e) { /* port bez linii sterujących */ }
    } catch (e) {
      setStatus("Nie udało się otworzyć portu: " + e.message + ". Czy nie jest otwarty w innym programie albo w okienku wgrywania?", true);
      return;
    }
    port = p;
    keepReading = true;
    const info = p.getInfo ? p.getInfo() : {};
    const usb = info.usbVendorId !== undefined
      ? info.usbVendorId.toString(16).padStart(4, "0") + ":" + (info.usbProductId || 0).toString(16).padStart(4, "0")
      : "nieznane";
    addLine("--- połączono (" + baud + " bodów, USB " + usb + ") ---");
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

  // Reset jak w esptool: krótki impuls na RTS (podłączonym przez mostek do EN), DTR zwolnione, żeby płytka
  // nie weszła w tryb wgrywania.
  async function resetBoard() {
    if (!port) return;
    try {
      await port.setSignals({ dataTerminalReady: false, requestToSend: true });
      await new Promise((r) => setTimeout(r, 120));
      await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      addLine("--- reset płytki ---");
    } catch (e) {
      setStatus("Reset z przeglądarki nie zadziałał (" + e.message + "). Naciśnij przycisk RESET albo EN na płytce.", true);
    }
  }

  async function sendCommand(text) {
    if (!port || !port.writable) return;
    // Pudełko radiowe samo wypisuje przyjęte polecenie (z ukrytym hasłem w `wifi`), więc strona go nie powtarza.
    const w = port.writable.getWriter();
    try {
      await w.write(new TextEncoder().encode(text + "\r\n"));
    } catch (e) {
      setStatus("Nie udało się wysłać polecenia: " + e.message, true);
    } finally {
      w.releaseLock();
    }
  }

  // ---- zapis do pliku ----
  // Z opcją „ukryj” plik nie zawiera klucza sieci Thread, datasetu ani tokenu (ciągi szesnastkowe od 32 znaków),
  // adresów IPv6, końcówek adresów IPv4 i MAC oraz identyfikatora pudełka. Nazwy sieci Wi-Fi pudełko samo nie wypisuje.
  function anonymize(text) {
    return text
      .replace(/(wifi:connected with )(.+?)(?=, aid = \d)/g, "$1[sieć Wi-Fi]")
      .replace(/(wifi\s+)"(?:[^"\\]|\\.)*"(\s+"(?:[^"\\]|\\.)*")?/g, (m, pre, pass) => pre + '"[ukryte]"' + (pass ? ' "[ukryte]"' : ""))
      .replace(/\b[0-9a-f]{32,}\b/gi, "[ukryte]")
      .replace(/((?:\bid|"id":\s*")\s*)[0-9a-f]{12}\b/gi, "$1[id]")
      .replace(/\b((?:[0-9a-f]{2}[:-]){3})(?:[0-9a-f]{2}[:-]){2}[0-9a-f]{2}\b/gi, "$1xx:xx:xx")
      .replace(/(?<![\w:])[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*::(?:[0-9a-f]{1,4}:)*[0-9a-f]{0,4}(?:\/\d{1,3})?/gi, (m) => (m.length > 3 && /\d/.test(m) ? "[adres IPv6]" : m))
      .replace(/\b(?:[0-9a-f]{0,4}:){3,7}[0-9a-f]{1,4}(?:\/\d{1,3})?(?:%\w+)?/gi, "[adres IPv6]")
      .replace(/\b(\d{1,3}\.\d{1,3})\.\d{1,3}\.\d{1,3}\b/g, "$1.x.x");
  }

  function saveLog() {
    let text = lines.join("\n") + "\n";
    if (el("console-anon").checked) text = anonymize(text);
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "matter2supla-konsola-" + new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + ".txt";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  if (!("serial" in navigator)) {
    el("console-controls").hidden = true;
    setStatus("Ta przeglądarka nie ma dostępu do portu szeregowego. Otwórz stronę w Chrome, Edge albo Operze na komputerze.", true);
    return;
  }
  el("console-connect").addEventListener("click", connect);
  el("console-disconnect").addEventListener("click", () => disconnect());
  el("console-reset").addEventListener("click", resetBoard);
  el("console-clear").addEventListener("click", () => { lines.length = 0; out.textContent = ""; updateButtons(); });
  el("console-save").addEventListener("click", saveLog);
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
  navigator.serial.addEventListener("disconnect", (ev) => { if (port && ev.target === port) disconnect("płytka odłączona"); });
  window.addEventListener("pagehide", () => disconnect());
  updateButtons();
})();
