// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Strona instalacji: wybór rodzaju firmware (pokazuje jedną sekcję, wybór w adresie po „#”, np. #zigbee),
// wersje firmware z manifestów, lista plików z sumami SHA-256 i ostrzeżenie o przeglądarce bez Web Serial.
// Bez JavaScriptu widać wszystkie trzy sekcje jedna pod drugą.
(function () {
  "use strict";
  const PANELS = ["thread", "zigbee", "pudelko"];
  const FAMILIES = {
    "ot-rcp": { dir: "firmware/ot-rcp/", label: (m) => "firmware: " + m.version },
    "thread-br": { dir: "firmware/thread-br/", label: (m, idf) => "wersja: " + m.version + (idf ? " · ESP-IDF " + idf : "") },
  };

  // ---- przeglądarka ----
  const notice = document.getElementById("browser-notice");
  if (notice) {
    // ESP Web Tools działa przez Web Serial, a bez niego (Chrome na Androidzie) przez WebUSB z własnymi sterownikami
    // mostków USB-UART; ostrzegamy tylko, gdy nie ma żadnej z tych dróg.
    let text = "";
    if (!("serial" in navigator) && !("usb" in navigator)) {
      text = "Ta przeglądarka nie ma dostępu do portu szeregowego ani do USB (Web Serial, WebUSB), więc nie wgra firmware. Otwórz tę stronę w Chrome, Edge albo Operze na komputerze z Windows, macOS albo Linuksem.";
    } else if (!window.isSecureContext) {
      text = "Strona jest otwarta bez HTTPS, więc przeglądarka nie pozwoli na dostęp do portu szeregowego. Otwórz ją przez https://.";
    } else if (!("serial" in navigator)) {
      text = "Ta przeglądarka nie ma Web Serial. Wgrywanie spróbuje użyć WebUSB (np. Chrome na Androidzie z płytką przez kabel OTG) - ta droga nie była sprawdzana z tym projektem, a zakładka Konsola w niej nie działa. Najpewniej: Chrome, Edge albo Opera na komputerze.";
      notice.classList.remove("bad");
    }
    if (text) {
      notice.textContent = text;
      notice.hidden = false;
    }
  }

  // ---- wybór firmware ----
  const chooser = document.getElementById("chooser");
  function show(name, scroll) {
    if (PANELS.indexOf(name) < 0) name = "thread";
    for (const p of PANELS) document.getElementById(p).hidden = p !== name;
    const input = chooser.querySelector('input[value="' + name + '"]');
    if (input && !input.checked) input.checked = true;
    if (scroll) document.getElementById(name).scrollIntoView({ block: "start" });
  }
  function fromHash() {
    const h = decodeURIComponent(location.hash.replace(/^#/, ""));
    return PANELS.indexOf(h) >= 0 ? h : null;
  }
  if (chooser) {
    chooser.addEventListener("change", (ev) => {
      if (ev.target.name !== "fw") return;
      show(ev.target.value, false);
      history.replaceState(null, "", "#" + ev.target.value);
    });
    window.addEventListener("hashchange", () => {
      const h = fromHash();
      if (h) show(h, true);
    });
    // Odnośniki „wybierz inny firmware” w treści sekcji.
    for (const a of document.querySelectorAll("a[data-pick]")) {
      a.addEventListener("click", (ev) => {
        ev.preventDefault();
        const name = a.getAttribute("data-pick");
        show(name, false);
        history.replaceState(null, "", "#" + name);
        chooser.scrollIntoView({ block: "start" });
        chooser.querySelector('input[value="' + name + '"]').focus();
      });
    }
    const initial = fromHash();
    show(initial || (chooser.querySelector("input:checked") || {}).value, Boolean(initial));
  }

  // ---- wersje i pliki ----
  function getText(url) {
    return fetch(url, { cache: "no-cache" }).then((r) => (r.ok ? r.text() : null)).catch(() => null);
  }
  function getJson(url) {
    return getText(url).then((t) => {
      try { return t ? JSON.parse(t) : null; } catch (e) { return null; }
    });
  }

  Object.keys(FAMILIES).forEach((family) => {
    const f = FAMILIES[family];
    Promise.all([getJson(f.dir + "manifest.json"), getText(f.dir + "idf-version.txt")]).then(([manifest, idf]) => {
      const labels = document.querySelectorAll('[data-version="' + family + '"]');
      if (!manifest || !manifest.version) {
        // Obraz strony bez tego firmware: zamiast przycisku, który skończyłby się błędem, krótka informacja.
        for (const b of document.querySelectorAll('esp-web-install-button[data-family="' + family + '"]')) b.hidden = true;
        for (const el of labels) el.textContent = "ten firmware nie jest jeszcze opublikowany na tej stronie";
        return;
      }
      const text = f.label(manifest, idf ? idf.trim() : "");
      for (const el of labels) el.textContent = text;
    });
  });

  // Lista plików z SHA256SUMS (format sha256sum: „<suma>  ./<plik>”), z odnośnikami do pobrania.
  for (const box of document.querySelectorAll("details[data-files]")) {
    const f = FAMILIES[box.getAttribute("data-files")];
    getText(f.dir + "SHA256SUMS").then((sums) => {
      const ul = box.querySelector("ul");
      const rows = (sums || "").split("\n").map((l) => /^([0-9a-f]{64})\s+\*?(?:\.\/)?(\S+)$/.exec(l.trim())).filter(Boolean);
      if (!rows.length) {
        box.hidden = true;
        return;
      }
      for (const [, hash, file] of rows) {
        const li = document.createElement("li");
        const a = document.createElement("a");
        a.href = f.dir + encodeURIComponent(file);
        a.textContent = file;
        a.setAttribute("download", file);
        const h = document.createElement("span");
        h.className = "hash";
        h.textContent = "SHA-256 " + hash;
        li.append(a, h);
        ul.appendChild(li);
      }
    });
  }
})();
