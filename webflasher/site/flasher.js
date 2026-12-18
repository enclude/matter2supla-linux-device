// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Strona instalacji: wybór radia (pokazuje jedną sekcję, wybór w adresie po „#”, np. #zigbee), wersje i pliki
// z bieżącego zestawu firmware (firmware/current: wydanie, a dopóki żadne wydanie nie ma firmware - wersja
// rozwojowa z gałęzi main) i ostrzeżenie o przeglądarce bez Web Serial. Bez JavaScriptu widać wszystkie sekcje.
(function () {
  "use strict";
  const PANELS = ["thread", "pudelko", "pudelko-zigbee", "zigbee"];

  // ---- przeglądarka ----
  const notice = document.getElementById("browser-notice");
  if (notice) {
    // ESP Web Tools działa przez Web Serial, a bez niego (Chrome na Androidzie) przez WebUSB z własnymi sterownikami
    // mostków USB-UART; ostrzegamy tylko, gdy nie ma żadnej z tych dróg.
    let text = "";
    if (!("serial" in navigator) && !("usb" in navigator)) {
      text = "Ta przeglądarka nie ma dostępu do portu szeregowego ani do USB (Web Serial, WebUSB), więc nie wgra firmware. Otwórz tę stronę w Chrome albo Edge na komputerze z Windows, macOS albo Linuksem.";
    } else if (!window.isSecureContext) {
      text = "Strona jest otwarta bez HTTPS, więc przeglądarka nie pozwoli na dostęp do portu szeregowego. Otwórz ją przez https://.";
    } else if (!("serial" in navigator)) {
      text = "Ta przeglądarka nie ma Web Serial. Wgrywanie spróbuje użyć WebUSB (np. Chrome na Androidzie z płytką przez kabel OTG) - ta droga nie była sprawdzana z tym projektem, a zakładka Konsola w niej nie działa. Najpewniej: Chrome albo Edge na komputerze.";
      notice.classList.remove("bad");
    }
    if (text) {
      notice.textContent = text;
      notice.hidden = false;
    }
  }

  // ---- wybór radia ----
  const inputs = Array.from(document.querySelectorAll('input[name="fw"]'));
  function show(name, scroll) {
    if (PANELS.indexOf(name) < 0) name = "thread";
    for (const p of PANELS) document.getElementById(p).hidden = p !== name;
    for (const i of inputs) i.checked = i.value === name;
    const s2 = document.querySelector('[data-step="wgranie"]');
    const s3 = document.querySelector('[data-step="dalej"]');
    if (s2) s2.setAttribute("href", "#" + name);
    if (s3) s3.setAttribute("href", "#dalej-" + name);
    if (scroll) document.getElementById(name).scrollIntoView({ block: "start" });
  }
  function fromHash() {
    const h = decodeURIComponent(location.hash.replace(/^#/, ""));
    const m = /^dalej-(.+)$/.exec(h);
    const name = m ? m[1] : h;
    return PANELS.indexOf(name) >= 0 ? name : null;
  }
  if (inputs.length) {
    for (const i of inputs) {
      i.addEventListener("change", () => {
        if (!i.checked) return;
        show(i.value, false);
        history.replaceState(null, "", "#" + i.value);
      });
    }
    window.addEventListener("hashchange", () => {
      const h = fromHash();
      if (h) show(h, false);
    });
    // Odnośniki „wybierz inny firmware” w treści sekcji.
    for (const a of document.querySelectorAll("a[data-pick]")) {
      a.addEventListener("click", (ev) => {
        ev.preventDefault();
        const name = a.getAttribute("data-pick");
        show(name, false);
        history.replaceState(null, "", "#" + name);
        document.getElementById("wybor").scrollIntoView({ block: "start" });
        const input = inputs.find((i) => i.value === name);
        if (input) input.focus();
      });
    }
    const initial = fromHash();
    show(initial || "thread", false);
    if (initial) {
      const target = document.getElementById(location.hash.replace(/^#/, ""));
      if (target) target.scrollIntoView({ block: "start" });
    }
  }

  // ---- wersje i pliki bieżącego zestawu ----
  const F = window.M2sFw;
  if (!F) return;
  F.load("current").then((fw) => {
    const label = document.getElementById("fw-channel");
    if (label) {
      label.textContent = "";
      const b = document.createElement("b");
      b.textContent = "firmware: ";
      label.appendChild(b);
      label.appendChild(document.createTextNode(fw ? F.describe(fw) : "nie jest jeszcze opublikowany"));
      if (fw && fw.channel !== "stable") {
        label.appendChild(document.createTextNode(" - wydania z firmware jeszcze nie ma"));
      }
    }
    for (const kind of ["ot-rcp", "thread-br", "zigbee-ncp"]) {
      const ok = F.hasKind(fw, kind);
      // Przycisk dopiero, gdy jego manifest i wszystkie obrazy z niego są w opublikowanym zestawie; do tego czasu
      // (i gdy czegoś brakuje) nieaktywny przycisk zastępczy „jeszcze nieopublikowane”.
      for (const b of document.querySelectorAll('esp-web-install-button[data-kind="' + kind + '"]')) {
        F.manifestReady(fw, kind, b.getAttribute("manifest")).then((ready) => F.setReady(b, ready));
      }
      for (const el of document.querySelectorAll('[data-version="' + kind + '"]')) {
        el.textContent = ok ? F.versionFor(fw, kind) : "ten firmware nie jest jeszcze opublikowany na tej stronie";
      }
      for (const box of document.querySelectorAll('details[data-files="' + kind + '"]')) {
        box.hidden = !ok || F.fillFiles(box.querySelector("ul"), fw, kind) === 0;
      }
    }
  });
})();
