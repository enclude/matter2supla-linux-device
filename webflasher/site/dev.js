// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Strona /dev: porównanie kanałów (wydanie i wersja rozwojowa), wgranie z wybranego kanału (manifesty dev-manifest-*
// zawsze pytają o kasowanie), lista wszystkich plików i zestaw diagnostyczny pudełka zbierany przez konsolę
// (console.js, window.M2sConsole). Treść spisów trafia na stronę wyłącznie jako tekst.
(function () {
  "use strict";
  const F = window.M2sFw;
  const C = window.M2sConsole;
  const el = (id) => document.getElementById(id);
  const fws = {};
  // Pudełko Zigbee po Wi-Fi z samym radiem (zigbee-rcp) wycofane ze strony 2026-12-18: bez przycisku wgrania; jego
  // pliki (OTA dla już używanych pudełek) zostają na liście wszystkich plików niżej.
  const DEV_MANIFEST = { "ot-rcp": "dev-manifest-ot-rcp.json", "thread-br": "dev-manifest-thread-br.json",
                         "zigbee-ncp": "dev-manifest-zigbee-ncp.json" };

  function cell(ch, f) {
    return document.querySelector('[data-ch="' + ch + '"][data-f="' + f + '"]');
  }

  function fillChannel(ch, fw) {
    if (!fw) {
      for (const f of ["version", "commit", "built", "idf", "secver", "signed"]) {
        const c = cell(ch, f);
        c.textContent = f === "version" ? "brak" : "";
        c.classList.add("na");
      }
      return;
    }
    const i = fw.index;
    cell(ch, "version").textContent = i.version;
    const cc = cell(ch, "commit");
    const url = F.commitUrl(i.commit);
    if (url) {
      const a = document.createElement("a");
      a.href = url;
      a.rel = "noopener";
      a.textContent = i.commit.slice(0, 12);
      cc.appendChild(a);
    } else {
      cc.textContent = "?";
    }
    cell(ch, "built").textContent = typeof i.built === "string" ? i.built.replace("T", " ").replace(/Z$/, " UTC") : "?";
    cell(ch, "idf").textContent = typeof i.idf === "string" ? i.idf : "?";
    const sv = new Set(i.files.filter((f) => Number.isInteger(f.security_version)).map((f) => f.security_version));
    cell(ch, "secver").textContent = sv.size ? Array.from(sv).join(", ") : "-";
    cell(ch, "signed").textContent = i.signed ? "podpisane" : "bez podpisu";
  }

  function kindLabel(f) {
    const chip = (f.chip || "").replace("esp32", "ESP32-").toUpperCase().replace("ESP32-", "ESP32-");
    const t = f.type === "ota" ? "OTA" : f.type === "partitions" ? "partycje" : "pełny";
    return f.kind + " · " + chip + (f.variant ? " · " + f.variant.toUpperCase() : "") + " · " + t;
  }

  let shown = 0;   // odpowiedzi o manifestach z poprzednio wybranego kanału są pomijane
  function showChannel(ch) {
    const fw = fws[ch];
    const token = ++shown;
    const status = el("ch-status");
    status.textContent = fw ? (ch === "stable" ? "Wydanie " : "Wersja rozwojowa ") + fw.index.version + "." : "Ten kanał nie ma jeszcze firmware.";
    status.classList.toggle("bad", !fw);
    for (const box of document.querySelectorAll("#devinstall .install")) {
      const kind = box.getAttribute("data-kind");
      const btn = box.querySelector("esp-web-install-button");
      const ok = F.hasKind(fw, kind);
      // Przycisk dopiero, gdy manifest i jego obrazy są w zestawie kanału; do tego czasu przycisk zastępczy.
      F.setReady(btn, ok ? null : false);
      if (ok) {
        const url = fw.base + DEV_MANIFEST[kind];
        btn.setAttribute("manifest", url);
        F.manifestReady(fw, kind, url).then((ready) => { if (token === shown) F.setReady(btn, ready); });
      }
      box.querySelector(".ver").textContent = ok ? F.versionFor(fw, kind) : "brak w tym kanale";
    }
    const body = el("files-body");
    body.textContent = "";
    const links = el("index-links");
    links.textContent = "";
    if (!fw) return;
    for (const name of ["firmware.json", "SHA256SUMS"]) {
      const a = document.createElement("a");
      a.className = "btn small";
      a.href = fw.base + name;
      a.textContent = name;
      a.setAttribute("download", name);
      links.appendChild(a);
    }
    for (const f of fw.index.files) {
      const tr = document.createElement("tr");
      const td1 = document.createElement("td");
      const a = document.createElement("a");
      a.href = fw.base + encodeURIComponent(f.name);
      a.textContent = f.name;
      a.setAttribute("download", f.name);
      td1.appendChild(a);
      const h = document.createElement("div");
      h.className = "hash";
      h.textContent = typeof f.sha256 === "string" ? f.sha256 : "?";
      td1.appendChild(h);
      const td2 = document.createElement("td");
      td2.textContent = kindLabel(f);
      const td3 = document.createElement("td");
      td3.textContent = F.size(f.size);
      const td4 = document.createElement("td");
      td4.textContent = Number.isInteger(f.security_version) ? String(f.security_version) : "";
      tr.append(td1, td2, td3, td4);
      body.appendChild(tr);
    }
  }

  if (F) {
    Promise.all([F.load("stable"), F.load("edge")]).then(([s, e]) => {
      fws.stable = s;
      fws.edge = e;
      fillChannel("stable", s);
      fillChannel("edge", e);
      const pick = e ? "edge" : "stable";
      for (const r of document.querySelectorAll('input[name="ch"]')) {
        r.checked = r.value === pick;
        r.addEventListener("change", () => { if (r.checked) showChannel(r.value); });
      }
      showChannel(pick);
    });
  }

  // ---- stan automatu na serwerze strony (firmware/automat.json) ----
  // Zmiany skryptów automatu w repozytorium nie wdrażają się same; ta ramka ma to pokazać, zanim ktoś zacznie szukać,
  // czemu nowy firmware nie dochodzi na stronę.
  const MAX_SILENCE_MS = 30 * 60 * 1000;
  const MAX_BUILD_MS = 2 * 60 * 60 * 1000;
  const when = (t) => (t ? t.replace("T", " ").replace(/Z$/, " UTC") : "?");
  const age = (t) => (t ? Date.now() - Date.parse(t) : 0);
  function commitLink(parent, c) {
    const a = document.createElement("a");
    a.href = F.commitUrl(c);
    a.rel = "noopener";
    a.textContent = c.slice(0, 12);
    parent.appendChild(a);
  }
  function showAutomat(a) {
    const box = el("automat-status");
    if (!box || !a) return;
    box.textContent = "";
    let bad = false;
    const line = (parts) => {
      const p = document.createElement("p");
      for (const x of parts) {
        if (typeof x === "string") p.appendChild(document.createTextNode(x));
        else commitLink(p, x.commit);
      }
      box.appendChild(p);
    };
    if (a.outdated.length) {
      bad = true;
      line(["Automat na serwerze starszy niż repozytorium" + (a.outdatedSince ? " (od " + when(a.outdatedSince) + ")" : "") +
            ": " + a.outdated.join(", ") + ". Wymaga ręcznego wdrożenia (webflasher/README.md, „Wdrożenie”); do tego czasu nowy rodzaj firmware może nie przejść sprawdzenia i nie trafić na stronę."]);
    }
    if (a.failed) {
      bad = true;
      line(["Wersja rozwojowa z commitu ", { commit: a.failed.commit }, " nie została opublikowana: " +
            (a.failed.stage === "sprawdzenie" ? "zestaw zbudowany, ale serwer go odrzucił przy sprawdzeniu" : "budowa nieudana") +
            (a.failed.at ? " (" + when(a.failed.at) + ")" : "") + ". Ponowienie po nowym commicie z firmware albo po wdrożeniu automatu."]);
    }
    const long = Boolean(a.building) && age(a.building.since) > MAX_BUILD_MS;
    if (a.building) {
      bad = bad || long;
      line(["Trwa budowa wersji rozwojowej z commitu ", { commit: a.building.commit }, " (od " + when(a.building.since) + ")" +
            (long ? " - podejrzanie długo, budowa mogła zostać przerwana." : "; zwykle ok. 35 minut.")]);
    }
    // W czasie budowy edge (ok. 35 min) kolejne uruchomienia czekają na blokadę - wtedy cisza jest normalna.
    if (age(a.checked) > MAX_SILENCE_MS && (!a.building || long)) {
      bad = true;
      line(["Automat nie zgłaszał się od " + when(a.checked) + " (zwykle co 10 minut): jest wstrzymany albo przestał działać."]);
    }
    box.classList.toggle("bad", bad);
    box.classList.toggle("info", !bad);
    box.hidden = !box.childNodes.length;
  }
  if (F) F.loadAutomat().then(showAutomat);

  // ---- zestaw diagnostyczny pudełka ----
  if (!C) return;
  const BASE_CMDS = ["status"];
  const THREAD_CMDS = ["ot state", "ot version", "ot channel", "ot counters mac", "ot neighbor table", "ot router table", "ot child table", "ot netdata show", "ot ipaddr", "ot br state"];
  const WAIT_MS = 1200;
  let report = "";
  let collecting = false;
  let capture = null;

  C.onLine((text) => { if (capture) capture.push(text); });

  function updateDiagButtons() {
    el("diag-collect").disabled = collecting || !C.connected();
    el("diag-save").disabled = collecting || !report;
    el("diag-send").disabled = collecting || !report;
  }
  setInterval(updateDiagButtons, 700);

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function run(cmd) {
    capture = [];
    if (!(await C.send(cmd))) return ["(nie wysłano)"];
    await sleep(WAIT_MS);
    const got = capture;
    capture = null;
    return got;
  }

  async function collect() {
    if (collecting || !C.connected()) return;
    collecting = true;
    report = "";
    updateDiagButtons();
    C.setStatus("Zbieranie danych z pudełka...");
    const parts = [];
    try {
      const st = await run("status");
      parts.push("> status", ...st, "");
      const text = st.join("\n");
      const isBox = /Matter2Supla|Thread BR|Zigbee/i.test(text);
      const isThread = /Thread: rola|thread-br|Thread BR/i.test(text) && !/zigbee-rcp/i.test(text);
      if (!isBox) {
        parts.push("(płytka nie odpowiedziała jak pudełko radiowe - to może być ot_rcp albo inna prędkość portu; ot_rcp nie ma poleceń)");
      } else if (isThread) {
        for (const c of THREAD_CMDS) {
          const r = await run(c);
          parts.push("> " + c, ...r, "");
        }
      }
      const head = C.reportHead(document.body.getAttribute("data-source") + ", zestaw diagnostyczny pudełka", ["Polecenia: " + BASE_CMDS.concat(isThread ? THREAD_CMDS : []).join(", "), "=== Odpowiedzi ===", ""]);
      report = head + C.anonymize(parts.join("\n") + "\n");
      const pre = el("diag-preview");
      pre.textContent = report;
      pre.hidden = false;
      C.setStatus("Zebrano. Przejrzyj podgląd poniżej przed pobraniem albo wysłaniem.");
    } finally {
      collecting = false;
      capture = null;
      updateDiagButtons();
    }
  }

  el("diag-collect").addEventListener("click", collect);
  el("diag-save").addEventListener("click", () => { if (report) C.saveText(report, "matter2supla-pudelko-diag-"); });
  el("diag-send").addEventListener("click", async () => {
    if (!report) return;
    el("diag-send").disabled = true;
    try { await C.postReport(C.tailBytes(report, C.MAX_SEND_BYTES), "zestaw diagnostyczny"); } finally { updateDiagButtons(); }
  });
})();
