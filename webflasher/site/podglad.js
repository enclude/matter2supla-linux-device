// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Podgląd konsoli udostępnionej ze strony wgrywania („Udostępnij podgląd na żywo”). Tylko do odczytu: pyta serwer co 2 s
// o nowy tekst sesji wskazanej identyfikatorem po znaku # w adresie.
(function () {
  "use strict";
  const out = document.getElementById("out");
  const state = document.getElementById("state");
  const follow = document.getElementById("follow");
  const save = document.getElementById("save");
  const id = location.hash.replace(/^#/, "");
  const PERIOD_MS = 2000;
  let pos = 0;
  let text = "";
  let fails = 0;
  let lastData = Date.now();

  function setState(msg, cls) {
    state.textContent = msg;
    state.className = cls || "";
  }

  function append(s) {
    if (!s) return;
    text += s;
    out.appendChild(document.createTextNode(s));
    if (follow.checked) out.scrollTop = out.scrollHeight;
    save.disabled = false;
  }

  async function poll() {
    let again = true;
    try {
      const r = await fetch("api/live/view/" + id + "?from=" + pos, { cache: "no-store" });
      if (r.status === 404) {
        setState(text ? "Podgląd zakończony (sesja wygasła). Zapis powyżej możesz pobrać." : "Nie ma takiego podglądu: został zakończony, wygasł albo link jest niepełny.", "bad");
        again = false;
      } else if (r.ok) {
        const j = await r.json();
        fails = 0;
        if (j.skipped && pos > 0) append("\n[... część zapisu pominięta ...]\n");
        else if (j.skipped) append("[... początek zapisu pominięty: podgląd trzyma tylko najnowszą część ...]\n");
        if (j.text) lastData = Date.now();
        append(j.text);
        pos = j.pos;
        if (j.ended) {
          setState("Udostępnianie zakończone przez nadawcę. Zapis powyżej możesz pobrać.", "");
          again = false;
        } else {
          const quiet = Math.round((Date.now() - lastData) / 1000);
          setState(quiet > 20 ? "Na żywo (bez nowych wierszy od " + quiet + " s)" : "Na żywo", "live");
        }
      } else if (r.status !== 429) {
        fails++;
      }
    } catch (e) {
      fails++;
    }
    if (again && fails >= 3) setState("Brak połączenia z serwerem; ponawiam...", "bad");
    if (again) setTimeout(poll, fails >= 3 ? 5000 : PERIOD_MS);
  }

  save.addEventListener("click", () => {
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "matter2supla-linux-podglad-" + new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19) + ".txt";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });

  if (!/^[0-9a-f]{32}$/.test(id)) {
    setState("Link do podglądu jest niepełny. Poproś o ponowne skopiowanie całego linku.", "bad");
    return;
  }
  poll();
})();
