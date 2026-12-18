// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Wspólne dla stron instalacji i /dev: odczyt spisu firmware (firmware/<kanał>/firmware.json, zapisuje go
// auto-update.sh na serwerze), opis wersji i lista plików z sumami SHA-256. Treść spisu trafia na stronę
// wyłącznie jako tekst (textContent), nigdy jako HTML.
(function () {
  "use strict";
  const REPO_URL = "https://github.com/enclude/matter2supla-linux-device";
  const BASES = { stable: "firmware/stable/", edge: "firmware/edge/", current: "firmware/current/" };

  function getText(url) {
    return fetch(url, { cache: "no-cache" }).then((r) => (r.ok ? r.text() : null)).catch(() => null);
  }

  // Spis kanału albo null, gdy kanał nie ma firmware. Pola sprawdzane tak, żeby błędny plik nie popsuł strony.
  function load(channel) {
    const base = BASES[channel];
    return getText(base + "firmware.json").then((t) => {
      let idx = null;
      try { idx = t ? JSON.parse(t) : null; } catch (e) { return null; }
      if (!idx || typeof idx.version !== "string" || !Array.isArray(idx.files)) return null;
      idx.files = idx.files.filter((f) => f && typeof f.name === "string" && /^[A-Za-z0-9._-]+$/.test(f.name));
      return { base: base, index: idx, channel: idx.channel === "stable" ? "stable" : "edge" };
    });
  }

  function hasKind(fw, kind) {
    return Boolean(fw) && fw.index.files.some((f) => f.kind === kind && f.type === "full");
  }

  // Czy przycisk instalacji może wskazywać `manifestUrl`: rodzaj jest w spisie kanału, manifest odpowiada i każdy
  // obraz, który wskazuje, jest w spisie. Inaczej ESP Web Tools otworzyłby okienko z błędem pobierania (np. nowy
  // rodzaj firmware, którego serwer jeszcze nie opublikował).
  function manifestReady(fw, kind, manifestUrl) {
    if (!hasKind(fw, kind) || typeof manifestUrl !== "string" || !manifestUrl) return Promise.resolve(false);
    const names = new Set(fw.index.files.map((f) => f.name));
    return getText(manifestUrl).then((t) => {
      let m = null;
      try { m = t ? JSON.parse(t) : null; } catch (e) { return false; }
      if (!m || !Array.isArray(m.builds) || !m.builds.length) return false;
      return m.builds.every((b) => b && Array.isArray(b.parts) && b.parts.length &&
        b.parts.every((p) => p && typeof p.path === "string" && names.has(p.path)));
    });
  }

  // Przycisk instalacji (esp-web-install-button) albo, gdy firmware nie jest opublikowany, nieaktywny przycisk
  // zastępczy obok niego (element [data-pending] w tym samym bloku .install). ready === null: jeszcze sprawdzane.
  function setReady(button, ready) {
    button.hidden = ready !== true;
    const box = button.closest(".install");
    const pending = box ? box.querySelector("[data-pending]") : null;
    if (!pending) return;
    pending.hidden = ready === true;
    pending.textContent = (pending.getAttribute("data-pending") || "Wgraj") + (ready === false ? " - jeszcze nieopublikowane" : "");
  }

  function size(n) {
    if (typeof n !== "number") return "";
    if (n < 1024) return n + " B";
    return n >= 1048576 ? (n / 1048576).toFixed(2).replace(".", ",") + " MB" : Math.round(n / 1024) + " KB";
  }

  function commitUrl(c) {
    return /^[0-9a-f]{40}$/.test(c || "") ? REPO_URL + "/commit/" + c : null;
  }

  // Krótki opis kanału: „wydanie v0.6.0” albo „wersja rozwojowa v0.5.1-238-gdf0b002 (main, 2026-12-17)”.
  function describe(fw) {
    const i = fw.index;
    const day = typeof i.built === "string" ? i.built.slice(0, 10) : "";
    return fw.channel === "stable" ? "wydanie " + i.version : "wersja rozwojowa " + i.version + " (gałąź main" + (day ? ", " + day : "") + ")";
  }

  // Wersja pokazywana przy przycisku: dla ot_rcp wersja ESP-IDF (przykład bez zmian), dla pudełek wersja zestawu.
  function versionFor(fw, kind) {
    const i = fw.index;
    const idf = typeof i.idf === "string" && i.idf ? "ESP-IDF " + i.idf : "";
    if (kind === "ot-rcp") return "firmware: " + (idf || "ot_rcp") + " · " + (fw.channel === "stable" ? "wydanie " + i.version : "wersja rozwojowa");
    return "wersja: " + i.version + (fw.channel === "stable" ? "" : " (rozwojowa)") + (idf ? " · " + idf : "");
  }

  // Lista plików rodzaju `kind` (albo wszystkich) w elemencie <ul>: odnośnik, rozmiar, numer bezpieczeństwa, suma.
  function fillFiles(ul, fw, kind) {
    ul.textContent = "";
    const files = fw.index.files.filter((f) => !kind || f.kind === kind);
    for (const f of files) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.href = fw.base + encodeURIComponent(f.name);
      a.textContent = f.name;
      a.setAttribute("download", f.name);
      li.appendChild(a);
      const meta = [];
      if (f.size) meta.push(size(f.size));
      if (f.type === "ota") meta.push("obraz aktualizacji (OTA)" + (Number.isInteger(f.security_version) ? ", numer bezpieczeństwa " + f.security_version : ""));
      if (f.type === "partitions") meta.push("tabela partycji");
      if (meta.length) {
        const m = document.createElement("span");
        m.className = "meta";
        m.textContent = " · " + meta.join(" · ");
        li.appendChild(m);
      }
      const h = document.createElement("span");
      h.className = "hash";
      h.textContent = "SHA-256 " + (typeof f.sha256 === "string" ? f.sha256 : "?");
      li.appendChild(h);
      ul.appendChild(li);
    }
    return files.length;
  }

  // Stan automatu na serwerze strony (firmware/automat.json, zapisuje go lib-repo.sh) albo null. Tylko pola o znanym
  // kształcie; tekst trafia na stronę wyłącznie przez textContent.
  function loadAutomat() {
    const COMMIT = /^[0-9a-f]{40}$/;
    const TIME = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/;
    const time = (v) => (typeof v === "string" && TIME.test(v) ? v : null);
    return getText("firmware/automat.json").then((t) => {
      let a = null;
      try { a = t ? JSON.parse(t) : null; } catch (e) { return null; }
      if (!a || typeof a !== "object" || !time(a.checked)) return null;
      const job = (j, extra) => (j && typeof j === "object" && COMMIT.test(j.commit || "") ? Object.assign({ commit: j.commit }, extra(j)) : null);
      return {
        checked: a.checked,
        outdated: Array.isArray(a.outdated) ? a.outdated.filter((n) => typeof n === "string" && /^[a-z_-]+\.(sh|py|yml)$/.test(n)) : [],
        outdatedSince: time(a.outdated_since),
        failed: job(a.edge_failed, (j) => ({ stage: j.stage === "budowa" || j.stage === "sprawdzenie" ? j.stage : null, at: time(j.at) })),
        building: job(a.edge_building, (j) => ({ since: time(j.since) })),
      };
    });
  }

  window.M2sFw = { load: load, hasKind: hasKind, manifestReady: manifestReady, setReady: setReady, loadAutomat: loadAutomat, size: size, commitUrl: commitUrl, describe: describe, versionFor: versionFor, fillFiles: fillFiles, REPO_URL: REPO_URL };
})();
