/* SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it> */
/* SPDX-License-Identifier: GPL-2.0-or-later */
"use strict";

const byId = (id) => document.getElementById(id);
const model = {
  iface: "", panel: "lan", password: "", importEsp: false, importZigbee: "none",
  thread: "none", threadPort: "", boxThread: "new", zigbee: "none", zigbeePort: "",
  zigbeeRadio: "znp", boxWifi: "ask", wifiSsid: "", wifiPassword: "", adopt: true,
  bluetooth: "phone", suplaServer: "", suplaMail: "", backup: "03:30",
  maintenance: false, panelUpdate: true, updateCheck: true, channelDeletion: "auto",
};
const plannedPorts = new Map();
const steps = [
  ["Punkt wyjścia", "Jak chcesz zacząć?", "Możesz zacząć od pustej bramki albo przygotować ją do importu istniejącej konfiguracji."],
  ["Radia", "Wybierz radia", "Wybierz sposób połączenia dla Thread i Zigbee. Możesz dodać radia także później w panelu."],
  ["Podłączenie", "Podłącz bramkę i radia", "Wskaż połączenie z siecią lokalną i porty podłączonych płytek."],
  ["Panel i konto", "Ustaw dostęp do panelu", "Zabezpiecz panel hasłem. Konto SUPLA możesz uzupełnić teraz lub po instalacji."],
  ["Sprawdzenie", "Sprawdź przed instalacją", "Po zatwierdzeniu kreator zainstaluje bramkę. Każde wgrywanie firmware zatwierdzisz osobno."],
];
const threadOptions = [
  ["usb", "Radio przy USB", "Radio z firmware ot_rcp zostaje przy bramce.", "usb"],
  ["box", "Pudełko przez Wi-Fi", "Płytkę podłącz przez USB na czas konfiguracji.", "wifi"],
  ["none", "Pomiń Thread", "Nadal możesz połączyć urządzenia Matter over Wi-Fi.", null],
];
const zigbeeOptions = [
  ["usb", "Radio przy USB", "Dongle lub płytka zostaje przy bramce.", "usb"],
  ["ncp", "Pudełko przez Wi-Fi", "Płytka ESP32-C5/C6 z koordynatorem Zigbee.", "wifi"],
  ["none", "Pomiń Zigbee", "Tę sieć możesz dodać później.", null],
];
const SESSION_NAME = "m2s-web-installer";
let token = "";
try {
  token = sessionStorage.getItem(SESSION_NAME) || "";
} catch {
  // Nadal można użyć kreatora w tej karcie, jeśli przeglądarka blokuje pamięć sesji.
}
let state = null;
let step = 0;
let working = false;
let submitted = false;
let closed = false;
let polling;
let advancedOpen = false;
let flashId;
let flashWord = "";

const content = byId("step-content");
const actions = byId("wizard-actions");

function node(tag, className = "", text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function group(className, ...children) {
  const element = node("div", className);
  element.append(...children.filter(Boolean));
  return element;
}

function button(label, event, className = "", glyph) {
  const control = node("button", className, label);
  control.type = "button";
  if (event) control.addEventListener("click", event);
  if (glyph) control.append(icon(glyph));
  return control;
}

function notice(text, className = "") {
  return node("p", "alert " + className, text);
}

function apply(id, value, redraw) {
  model[id] = value;
  if (redraw) handleChange(id);
}

function field(id, label, options = {}) {
  const wrapper = node("div", "field");
  const caption = node("label", "", label);
  caption.htmlFor = id;
  const control = node(options.choices ? "select" : "input");
  control.id = id;
  control.name = id;
  if (options.choices) {
    for (const [value, text] of options.choices) {
      const item = node("option", "", text);
      item.value = value;
      control.append(item);
    }
  } else {
    control.type = options.type || "text";
    control.autocomplete = options.autocomplete || "off";
    if (options.placeholder) control.placeholder = options.placeholder;
    if (options.maxLength) control.maxLength = options.maxLength;
    if (options.minLength) control.minLength = options.minLength;
  }
  control.required = Boolean(options.required);
  control.disabled = Boolean(options.disabled);
  control.value = model[id];
  control.addEventListener("input", () => {
    if (options.onInput) options.onInput(control.value);
    else apply(id, control.value, options.redraw);
  });
  wrapper.append(caption, control);
  if (options.hint) {
    const hint = node("p", "hint", options.hint);
    hint.id = id + "-hint";
    control.setAttribute("aria-describedby", hint.id);
    wrapper.append(hint);
  }
  return wrapper;
}

function option(id, label, hint, { value, disabled = false, redraw = false, glyph, onChange } = {}) {
  const wrapper = node("label", "option");
  const control = node("input");
  const checkbox = value === undefined;
  control.type = checkbox ? "checkbox" : "radio";
  control.name = id;
  control.id = checkbox ? id : id + "-" + value;
  control.disabled = disabled;
  control.checked = checkbox ? model[id] : model[id] === value;
  if (!checkbox) control.value = value;
  control.addEventListener("change", () => {
    if (onChange) onChange(control.checked);
    else apply(id, checkbox ? control.checked : control.value, redraw);
  });
  const copy = node("span", "option-text");
  copy.append(node("span", "", label));
  if (hint) copy.append(node("span", "hint", hint));
  wrapper.append(control);
  if (glyph) wrapper.append(icon(glyph));
  wrapper.append(copy);
  return wrapper;
}

function options(id, label, values) {
  const element = node("fieldset", "stack compact");
  element.append(node("legend", "", label));
  for (const [value, title, hint, glyph] of values) {
    element.append(option(id, title, hint, { value, glyph, redraw: true }));
  }
  return element;
}

function handleChange(id) {
  if (id === "importEsp") {
    // Cofnięcie wyboru kopii cofa też zgodę udzieloną na potrzeby importu.
    model.maintenance = false;
    if (model.importEsp) {
      model.suplaServer = "";
      model.suplaMail = "";
      if (model.thread === "none") model.thread = "box";
    }
  }
  if (id === "importZigbee") {
    if (model.importZigbee === "z2s") {
      model.zigbee = "ncp";
      model.zigbeePort = "";
    } else if (model.importZigbee === "z2m" && model.zigbee === "none") {
      model.zigbee = "ncp";
    }
  }
  if (id === "thread") model.threadPort = "";
  if (id === "zigbee") model.zigbeePort = "";
  if (["thread", "threadPort"].includes(id)) plannedPorts.delete("thread");
  if (["zigbee", "zigbeePort", "importZigbee"].includes(id)) plannedPorts.delete("zigbee");
  if (id === "panel" && model.panel === "local" && model.bluetooth === "phone") {
    model.bluetooth = state.bluetooth ? "host" : "none";
  }
  const switching = document.activeElement?.id;
  render();
  byId(switching)?.focus({ preventScroll: true });
}

function selectedPort(role) {
  return state.ports.find(({ id }) => id === model[role + "Port"]);
}

function matchingPorts(role) {
  const otherRole = role === "thread" ? "zigbee" : "thread";
  const existing = model[role] === "usb" && role === "zigbee";
  return state.ports.filter(({ id, busy, kind }) => (
    !busy && id !== model[otherRole + "Port"] &&
    (existing ? kind === "zigbee-znp" || kind === "zigbee-ezsp" : kind === "esp")
  ));
}

function needsPort(role) {
  return !["none", "box", "ncp"].includes(model[role]);
}

function targetFirmware(role) {
  if (role === "thread") return model.thread === "usb" ? "ot_rcp" : "thread-br";
  return model.zigbee === "usb" ? "" : model.zigbee === "esp" ? "ot_rcp" : "zigbee-ncp";
}

function boxPorts() {
  return [
    model.thread === "box" ? selectedPort("thread") : null,
    model.zigbee === "ncp" ? selectedPort("zigbee") : null,
  ].filter(Boolean);
}

function diagram() {
  const figure = byId("diagram").content.firstElementChild.cloneNode(true);
  const radios = figure.querySelector(".diagram-radios");
  for (const [role, label, wifi] of [
    ["thread", "Thread", model.thread === "box"], ["zigbee", "Zigbee", model.zigbee === "ncp"],
  ]) {
    if (model[role] === "none") continue;
    const link = node("div", "diagram-link" + (wifi ? " wireless" : ""));
    const linkLabel = node("span");
    linkLabel.append(icon(wifi ? "wifi" : "usb"), document.createTextNode(wifi ? "Wi-Fi" : "USB"));
    link.append(linkLabel);
    const radio = node("strong");
    radio.append(icon("radio"), document.createTextNode(label));
    radios.append(group("diagram-radio", link, radio));
  }
  if (!radios.childElementCount) {
    figure.append(node("p", "diagram-none", "Bramka obsłuży Matter przez Wi-Fi."));
  }
  return figure;
}

function startFields() {
  const choices = [
    ["none", "Bez importu Zigbee"], ["z2m", "Kopia Zigbee2MQTT"], ["z2s", "Kopia Zigbee2SUPLA (Z2S)"],
  ];
  return group("stack",
    option("importEsp", "Mam kopię bramki Matter2Supla ESP (.m2s)",
      "W panelu wybierzesz pełny import albo samą sieć Thread i sparowane urządzenia Matter.", { redraw: true, glyph: "box" }),
    model.importEsp ? option("maintenance", "Zezwalam na import z panelu",
      "To uprawnienie pozwala też odtwarzać kopie i przywracać stan początkowy. Daje posiadaczowi hasła panelu pełną kontrolę nad hostem.") : null,
    field("importZigbee", "Istniejąca sieć Zigbee", { choices, redraw: true }),
    model.importEsp || model.importZigbee !== "none"
      ? notice("Pliki kopii wybierzesz po instalacji w panelu. Jeśli wskazujesz dwie kopie, zaczniesz od pliku .m2s.")
      : null);
}

function radioFields() {
  const type = ["ncp-usb", "esp"].includes(model.zigbee) ? model.zigbee : "usb";
  const zigbee = options("zigbee", "Zigbee", zigbeeOptions);
  if (type !== "usb") zigbee.querySelector("input[value=usb]").checked = true;
  if (model.importZigbee === "z2s") {
    for (const input of zigbee.querySelectorAll("input")) input.disabled = true;
  } else if (model.importZigbee === "z2m") {
    zigbee.querySelector("input[value=none]").disabled = true;
  }
  const cableChoices = [["usb", "Dongle USB z koordynatorem"], ["ncp-usb", "Płytka ESP z zigbee-ncp"], ["esp", "Płytka ESP z ot_rcp (Ziggurat)"]];
  const typeField = field("zigbeeUsb", "Rodzaj radia Zigbee przy USB", {
    choices: cableChoices,
    onInput: (value) => apply("zigbee", value, true),
  });
  const control = typeField.querySelector("select");
  control.value = type;
  return group("hardware-layout",
    group("stack", options("thread", "Thread", threadOptions), zigbee,
      model.zigbee === "usb" || type !== "usb" ? typeField : null,
      model.importZigbee === "z2s" ? notice("Kopia Z2S wymaga pudełka Zigbee z koordynatorem przez Wi-Fi.") : null),
    diagram());
}

function portLabel(port) {
  return [port.path, port.product, port.firmware].filter(Boolean).join(" · ");
}

function portFields(role) {
  const targets = matchingPorts(role);
  const name = role === "thread" ? "Thread" : "Zigbee";
  const port = selectedPort(role);
  const target = targetFirmware(role);
  const mustFlash = Boolean(port?.probed && target && port.firmware !== target);
  const denied = mustFlash && (port.network || (target !== "ot_rcp" && port.usb === "303a:1001"));
  const placeholder = needsPort(role) ? "Wybierz port" : "Przejmę później w panelu";
  const details = group("stack compact section-box",
    field(role + "Port", "Port USB · " + name, {
      choices: [["", placeholder], ...targets.map((part) => [part.id, portLabel(part)])], redraw: true, required: needsPort(role),
    }),
    port?.kind === "esp" && !port.probed ? notice("Przed użyciem tej płytki sprawdź firmware, używając przycisku nad listą.") : null,
    !targets.length ? node("p", "hint", "Brak wolnego, zgodnego portu. Podłącz radio i odśwież listę.") : null);
  if (port?.claimed) {
    details.append(notice("To pudełko ma właściciela. Zwolnij je w poprzedniej bramce przed użyciem.", "warning"));
  } else if (mustFlash) {
    if (denied) {
      details.append(notice(port.usb === "303a:1001" && target !== "ot_rcp"
        ? "Natywne USB Espressif: wgraj firmware z konsolą USB ręcznie albo użyj adaptera USB-UART na UART0."
        : "Przed zmianą firmware płytka musi być zwolniona i bez zapisanej sieci.", "warning"));
    } else {
      const plan = option("plan-" + role, "Zaplanuj wgranie " + target,
        "Wgranie skasuje pamięć płytki. Przed zapisem jeszcze raz potwierdzisz decyzję.", {
          onChange: (checked) => {
            if (checked) plannedPorts.set(role, port.id);
            else plannedPorts.delete(role);
            render();
            byId("plan-" + role)?.focus({ preventScroll: true });
          },
        });
      plan.querySelector("input").checked = plannedPorts.get(role) === port.id;
      details.append(plan);
    }
  }
  return details;
}

function connectionFields() {
  const interfaces = state.interfaces.map(({ name, address, ipv6 }) =>
    [name, [name, address, ipv6 ? "" : "IPv6 wyłączone"].filter(Boolean).join(" · ")]);
  const connectRadios = model.thread !== "none" || model.zigbee !== "none";
  const chosenBoxes = boxPorts();
  const canKeepWifi = chosenBoxes.length > 0 && chosenBoxes.every((port) => port.wifi && !flashPorts().includes(port.id));
  const wifiMode = canKeepWifi ? model.boxWifi : "ask";
  const elements = [field("iface", "Interfejs sieci lokalnej", { choices: [["", "Wybierz interfejs"], ...interfaces],
    required: true, hint: "Najlepiej użyć połączenia przewodowego z włączonym IPv6." })];
  if (connectRadios) {
    const refresh = button("Odśwież listę", () => scan(false), "", "loop");
    const probe = button("Sprawdź firmware", () => scan(true));
    refresh.id = "refresh-ports";
    probe.id = "probe-ports";
    refresh.disabled = probe.disabled = working || state.status === "scanning";
    const tools = group("port-tools", refresh, probe,
      node("p", "hint", "Sprawdzenie firmware może zrestartować wolne płytki z CH340. Zamknij monitor portu. W LXC sprawdź zajętość portów także na hoście."),
      state.status === "scanning" || working ? node("p", "hint", "Trwa sprawdzanie portów…") : null);
    elements.push(tools);
    const ports = node("ul", "port-list");
    for (const port of state.ports) {
      const row = node("li");
      row.append(node("strong", "", portLabel(port)), node("span", "port-status",
        port.busy ? "Zajęty" : port.firmware || port.kind.startsWith("zigbee-") ? "Rozpoznany"
          : port.probed ? "Firmware nieustalony" : "Niesprawdzony"));
      ports.append(row);
    }
    const roles = group("cols",
      model.thread !== "none" ? portFields("thread") : null, model.zigbee !== "none" ? portFields("zigbee") : null);
    elements.push(ports.childElementCount ? ports : notice("Brak wykrytych portów USB."), roles);
  }
  if (chosenBoxes.length) {
    const wifi = group("stack compact section-box", node("h2", "", "Sieć pudełka radiowego"));
    if (canKeepWifi) {
      wifi.append(field("boxWifi", "Ustawienia Wi-Fi", {
        choices: [["ask", "Ustaw nową sieć Wi-Fi"], ["keep", "Zachowaj zapisaną sieć"]], redraw: true,
      }));
    }
    if (wifiMode === "ask") {
      wifi.append(
        group("cols",
          field("wifiSsid", "Nazwa sieci Wi-Fi (SSID)", { required: true, maxLength: 32, hint: "Ta sama sieć lokalna co bramka." }),
          field("wifiPassword", "Hasło sieci Wi-Fi", {
            type: "password", maxLength: 64, hint: "Pozostaw puste dla sieci otwartej.",
          })),
        node("p", "hint", "ESP32-C6: wybierz sieć 2,4 GHz. Dla ESP32-C5 wybierz 5 GHz, jeśli zasięg jest dobry. Wyłącz izolację klientów."));
    }
    wifi.append(option("adopt", "Przejmij pudełko po instalacji", "Zostaw kabel USB podłączony do końca przejęcia.", { redraw: true }));
    if (model.thread === "box" && selectedPort("thread") && model.adopt && !model.importEsp) {
      wifi.append(field("boxThread", "Sieć Thread", {
        choices: [["new", "Utwórz nową sieć"], ["none", "Ustawię sieć później w panelu"]],
      }));
    }
    elements.push(wifi);
  }
  return group("stack", ...elements);
}

function panelFields() {
  const password = field("password", "Hasło panelu", { type: "password", required: true, minLength: 10, maxLength: 128,
    hint: "10-128 znaków. Bez spacji, cudzysłowów, apostrofów i znaków # $ ` \\.", autocomplete: "new-password" });
  const generate = button("Wylosuj hasło", () => {
    const entropy = crypto.getRandomValues(new Uint8Array(24));
    model.password = Array.from(entropy, (value) => value.toString(16).padStart(2, "0")).join("");
    const input = byId("password");
    input.value = model.password;
    input.type = "text";
    visibility.textContent = "Ukryj hasło";
    visibility.setAttribute("aria-pressed", "true");
    passwordHint.hidden = false;
    input.focus();
    input.select();
  });
  const visibility = button("Pokaż hasło", () => {
    const input = byId("password");
    input.type = input.type === "password" ? "text" : "password";
    visibility.textContent = input.type === "password" ? "Pokaż hasło" : "Ukryj hasło";
    visibility.setAttribute("aria-pressed", String(input.type === "text"));
  });
  visibility.setAttribute("aria-pressed", "false");
  const passwordHint = notice("Zachowaj wylosowane hasło w menedżerze haseł przed przejściem dalej.");
  passwordHint.hidden = true;
  passwordHint.setAttribute("role", "status");
  const bluetooth = [["none", "Bez parowania przez Bluetooth"]];
  if (state.bluetooth) bluetooth.unshift(["host", "Adapter Bluetooth bramki"]);
  if (model.panel === "lan") bluetooth.unshift(["phone", "Telefon z Androidem (Chrome)"]);
  const advanced = node("details", "section-box");
  advanced.open = advancedOpen;
  advanced.addEventListener("toggle", () => { advancedOpen = advanced.open; });
  advanced.append(node("summary", "", "Ustawienia zaawansowane"),
    group("stack compact",
      field("backup", "Godzina codziennej kopii (GG:MM lub off)"),
      !model.importEsp ? option("maintenance", "Zezwalaj na import, odtwarzanie i reset z panelu",
        "Daje posiadaczowi hasła panelu pełną kontrolę nad hostem.") : null,
      option("panelUpdate", "Zezwalaj na aktualizację z panelu"),
      option("updateCheck", "Pokazuj informacje o nowych wydaniach"),
      field("channelDeletion", "Usuwanie kanałów SUPLA Cloud", {
        choices: [["auto", "Domyślnie"], ["on", "Włączone"], ["off", "Wyłączone"]],
        hint: "SUPLA zapamiętuje przyjęte ustawienie na stałe.",
      })));
  const account = model.importEsp ? notice("Przy pełnej migracji konto SUPLA pochodzi z kopii .m2s. Przy imporcie samej sieci ustawisz je później w panelu.")
    : group("cols", field("suplaMail", "E-mail konta SUPLA", { type: "email" }),
      field("suplaServer", "Serwer SUPLA (opcjonalny)", {
        placeholder: "Automatyczny wybór SUPLA Cloud",
        hint: "Przy pustym polu klient SUPLA wysyła e-mail i GUID bramki przez HTTPS, aby poznać serwer publicznej chmury. Dla prywatnej instancji wpisz nazwę jej serwera.",
      }));
  return group("stack",
    field("panel", "Dostęp do panelu", { choices: [["lan", "W sieci lokalnej · HTTPS"], ["local", "Tylko na bramce"]], redraw: true }),
    password, group("port-tools", generate, visibility), passwordHint,
    field("bluetooth", "Parowanie Matter przez Bluetooth", { choices: bluetooth }),
    account, advanced);
}

function reviewRow(label, value, edit) {
  const row = group("review-item", node("dt", "", label), node("dd", "", value));
  row.append(button("Zmień", () => go(edit)));
  row.lastElementChild.setAttribute("aria-label", "Zmień: " + label);
  return row;
}

function radioSummary(role) {
  const value = model[role];
  const port = selectedPort(role);
  if (value === "none") return "Pominięte";
  const wifi = value === "box" || value === "ncp";
  const connection = wifi ? "Pudełko przez Wi-Fi" : "Radio przy USB";
  const description = port ? " · " + port.path : wifi ? " · przejęcie później" : "";
  return connection + description;
}

function reviewFields() {
  const reviews = node("dl", "review");
  const migration = [
    model.importEsp ? "Kopia bramki ESP (.m2s)" : "",
    model.importZigbee === "z2m" ? "Kopia Zigbee2MQTT" : "",
    model.importZigbee === "z2s" ? "Kopia Zigbee2SUPLA (Z2S)" : "",
  ].filter(Boolean);
  reviews.append(
    reviewRow("Import", migration.join(" · ") || "Nowa bramka", 0),
    reviewRow("Thread", radioSummary("thread"), 1),
    reviewRow("Zigbee", radioSummary("zigbee"), 1),
    reviewRow("Sieć lokalna", model.iface, 2),
    reviewRow("Panel", model.panel === "lan" ? "HTTPS w sieci lokalnej" : "Dostęp wyłącznie na bramce", 3),
    reviewRow("Konto SUPLA", model.suplaMail ? (model.suplaServer || "SUPLA Cloud (automatycznie)") : (model.importEsp ? "Z kopii lub później w panelu" : "Do ustawienia w panelu"), 3),
    reviewRow("Import ESP, odtwarzanie i reset", model.maintenance ? "Dozwolone z panelu" : "Tylko na hoście", model.importEsp ? 0 : 3),
    reviewRow("Kopia zapasowa", model.backup === "off" ? "Bez harmonogramu" : "Codziennie o " + model.backup, 3));
  const flash = flashPorts().map((id) => state.ports.find((port) => port.id === id)?.path).filter(Boolean);
  return group("stack", group("hardware-layout", reviews, diagram()), flash.length
    ? notice("Zaplanowane wgranie firmware: " + flash.join(", ") + ". W razie potrzeby instalator doinstaluje python3-venv i przygotuje esptool. Wgranie potwierdzisz osobno.", "warning")
    : null,
    node("p", "hint", "Przed wybraniem „Zainstaluj bramkę” możesz zmienić ustawienia lub przerwać konfigurację."));
}

function flashPorts() {
  return ["thread", "zigbee"].flatMap((role) => {
    const port = selectedPort(role);
    const target = targetFirmware(role);
    return port?.probed && target && port.firmware !== target && plannedPorts.get(role) === port.id ? [port.id] : [];
  });
}

function installOptions() {
  const boxes = boxPorts();
  const askWifi = boxes.length > 0 && (model.boxWifi === "ask" || boxes.some((port) => !port.wifi || flashPorts().includes(port.id)));
  const adopt = boxes.length > 0 && model.adopt;
  const zigbee = selectedPort("zigbee");
  return {
    ...model,
    adopt,
    boxWifi: askWifi ? "ask" : "keep",
    wifiSsid: askWifi ? model.wifiSsid : "",
    wifiPassword: askWifi ? model.wifiPassword : "",
    boxThread: adopt && model.thread === "box" && selectedPort("thread") && !model.importEsp ? model.boxThread : "none",
    zigbeeRadio: zigbee?.kind === "zigbee-ezsp" ? "ezsp" : "znp",
    flashPorts: flashPorts(),
    confirmed: true,
  };
}

function checkStep(index) {
  const form = byId("wizard-form");
  if (index === step && !form.reportValidity()) return false;
  const config = installOptions();
  let problem = "";
  if (index === 0 && model.importEsp && !model.maintenance) {
    problem = "Do importu kopii .m2s potrzebna jest osobna zgoda na import z panelu.";
  }
  if (index === 1 && model.importZigbee !== "none" && model.zigbee === "none") {
    problem = "Wybierz radio Zigbee, aby przenieść dotychczasową sieć.";
  }
  if (index === 2) {
    if (!state.interfaces.some(({ name }) => name === model.iface)) {
      problem = "Wybierz dostępny interfejs sieci lokalnej.";
    }
    for (const [role, label] of [["thread", "Thread"], ["zigbee", "Zigbee"]]) {
      if (model[role] === "none") continue;
      const port = selectedPort(role);
      const target = targetFirmware(role);
      if ((needsPort(role) || model[role + "Port"]) && (!port || !matchingPorts(role).includes(port))) {
        problem = "Wybierz dostępny port dla radia " + label + ".";
      } else if (port?.claimed) {
        problem = "Zwolnij pudełko " + label + " w poprzedniej bramce albo wybierz inne radio.";
      } else if (port?.kind === "esp" && !port.probed) {
        problem = "Sprawdź firmware płytki " + label + " przed kontynuowaniem.";
      } else if (port && target && port.firmware !== target) {
        if (port.network || (target !== "ot_rcp" && port.usb === "303a:1001")) {
          problem = "Wybierz zgodną płytkę " + label + " albo przygotuj ją przed instalacją.";
        } else if (plannedPorts.get(role) !== port.id) {
          problem = "Zaplanuj wgranie właściwego firmware dla radia " + label + ".";
        }
      }
      if (problem) break;
    }
    if (!problem && config.boxWifi === "ask") {
      const bytes = (value) => new TextEncoder().encode(value).length;
      const password = config.wifiPassword;
      if (!bytes(config.wifiSsid) || bytes(config.wifiSsid) > 32 || /[\r\n\x00]/.test(config.wifiSsid)) {
        problem = "Nazwa sieci Wi-Fi musi mieć od 1 do 32 bajtów.";
      } else if (password && !/^[\da-f]{64}$/i.test(password) && (bytes(password) < 8 || bytes(password) > 63 || /[\r\n\x00]/.test(password))) {
        problem = "Hasło Wi-Fi musi mieć 8-63 bajtów albo 64 cyfry szesnastkowe.";
      }
    }
  }
  if (index === 3) {
    if (model.password.length < 10 || model.password.length > 128 || /[\s\x00-\x1f\x7f"'#$`\\]/u.test(model.password)) {
      problem = "Ustaw hasło panelu zgodne z wymaganiami pod polem hasła.";
    } else if (model.suplaServer && !model.suplaMail) {
      problem = "Podaj e-mail konta SUPLA albo pozostaw oba pola puste.";
    } else if (model.suplaServer && !/^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$/.test(model.suplaServer)) {
      problem = "Wpisz nazwę serwera SUPLA bez adresu https://.";
    } else if (model.suplaMail && !/^[^@\s"'#$`\\]+@[^@\s"'#$`\\]+\.[^@\s"'#$`\\]+$/u.test(model.suplaMail)) {
      problem = "Wpisz poprawny adres e-mail konta SUPLA.";
    } else if (model.backup !== "off" && !/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(model.backup)) {
      problem = "Wpisz godzinę kopii w formacie GG:MM lub wpisz off.";
    }
  }
  if (problem) showError("wizard-error", problem);
  return !problem;
}

function safePanelLink() {
  if (!state.url) return null;
  try {
    const url = new URL(state.url);
    if (url.username || url.password || url.port !== "8099" || url.pathname !== "/" || url.search) return null;
    return url.protocol === "https:" || (url.protocol === "http:" && url.hostname === "127.0.0.1") ? url : null;
  } catch {
    return null;
  }
}

function statusFields() {
  if (closed && state.status !== "done") return notice("Możesz zamknąć tę kartę.");
  if (state.status === "done") {
    const link = safePanelLink();
    const next = [];
    if (model.importEsp || link?.hash.startsWith("#start-esp")) {
      next.push(node("li", "", "W panelu zaloguj się hasłem ustawionym w kreatorze i wybierz kopię bramki ESP (.m2s)."));
    }
    if (model.importZigbee !== "none" || /-(z2m|z2s)$/.test(link?.hash || "")) {
      next.push(node("li", "", "W formularzu migracji Zigbee wybierz kopię koordynatora."));
    }
    const list = node("ol", "stack compact");
    list.append(...next);
    const open = node("a", "button primary completion-link", "Otwórz panel");
    open.append(icon("next"));
    if (link) {
      open.href = link.href;
      open.referrerPolicy = "no-referrer";
    }
    const local = link?.protocol === "http:" ? group("stack compact",
      notice("Panel jest dostępny na bramce. Jeśli korzystasz z innego komputera, najpierw otwórz tunel SSH w jego terminalu."),
      node("code", "", "ssh -L 8099:127.0.0.1:8099 <użytkownik>@<adres-bramki>")) : null;
    const readiness = !state.panelReady
      ? notice("Panel jeszcze nie odpowiedział. Odczekaj chwilę i spróbuj go otworzyć. Jeśli nadal nie odpowiada, sprawdź komunikaty w terminalu.", "warning")
      : null;
    return group("stack run-status", readiness, local, next.length ? list : null,
      link ? open : notice("Otwórz adres panelu podany w terminalu."));
  }
  if (state.status === "error") {
    return group("stack run-status", notice(state.message || "Instalacja zatrzymała się.", "error"),
      node("p", "muted", state.canRetry
        ? "Możesz wrócić do ustawień. Wybierz ponownie porty, sprawdź płytki i wpisz hasła. Instalator poczeka na nowe potwierdzenie."
        : "Na hoście są już dane bramki. Zachowaj je i sprawdź dziennik /var/log/matter2supla-install.log."));
  }
  if (state.status === "flash" && state.flash) {
    const flash = state.flash;
    if (flashId !== flash.id) {
      flashId = flash.id;
      flashWord = "";
    }
    const check = node("dl", "review");
    for (const [label, value] of [
      ["Port", flash.port], ["Układ", flash.chip], ["Pamięć", flash.size],
      ["Firmware", [flash.image, flash.version].filter(Boolean).join(" · ")],
    ]) {
      check.append(group("review-item", node("dt", "", label), node("dd", "", value || "Nie podano")));
    }
    const label = node("label", "", "Aby potwierdzić, wpisz WGRYWAJ");
    label.htmlFor = "flash-word";
    const word = node("input");
    word.id = "flash-word";
    word.autocomplete = "off";
    word.spellcheck = false;
    word.value = flashWord;
    const confirmButton = button("Wgraj firmware", () => confirmFlash(flashWord), "primary");
    confirmButton.disabled = flashWord !== "WGRYWAJ" || working;
    word.addEventListener("input", () => {
      flashWord = word.value;
      confirmButton.disabled = flashWord !== "WGRYWAJ" || working;
    });
    const cancelButton = button("Anuluj wgrywanie", () => confirmFlash(""));
    cancelButton.disabled = working;
    return group("stack run-status",
      check, notice(flash.blank
        ? "Odczyt wskazuje pustą pamięć. Wgranie wymaże całą pamięć płytki."
        : "Wgranie wymaże całą pamięć płytki, w tym zapisane ustawienia i sieci.", "warning"),
      group("field", label, word), group("port-tools", cancelButton, confirmButton));
  }
  const progress = node("progress");
  progress.max = 100;
  if (Number.isFinite(state.percent)) progress.value = state.percent;
  progress.setAttribute("aria-label", "Postęp instalacji");
  const description = node("p", "muted", state.message || "Przygotowanie instalacji…");
  description.setAttribute("role", "status");
  return group("stack run-status", progress, description);
}

function showError(id, message) {
  const alert = byId(id);
  const omit = [model.password, model.wifiPassword, byId("code").value].filter(Boolean);
  for (const value of omit) message = message.replaceAll(value, "••••");
  alert.textContent = message;
  alert.hidden = !message;
}

function showProgress() {
  byId("step-counter").textContent = "Krok " + (step + 1) + " z " + steps.length;
  byId("steps-progress").value = step + 1;
  const list = byId("step-list");
  list.replaceChildren();
  steps.forEach(([label], index) => {
    const item = node("li");
    const link = index < step && !submitted && !closed ? button("", () => go(index)) : node("span", "step");
    const number = node("span", "step-number", index < step ? "" : index + 1);
    number.setAttribute("aria-hidden", "true");
    if (index < step) number.append(icon("check"));
    link.append(number, node("span", "step-name", label));
    if (index === step) link.setAttribute("aria-current", "step");
    item.append(link);
    list.append(item);
  });
}

function render() {
  const [, title, description] = steps[step];
  let heading = title;
  let lead = description;
  if (closed) {
    heading = "Kreator zamknięty";
    lead = "";
  } else if (submitted) {
    const runtimeTitles = {
      done: ["Bramka jest gotowa", "Otwórz panel Matter2Supla, aby dokończyć konfigurację i dodać urządzenia."],
      flash: ["Potwierdź wgranie firmware", "Sprawdź, czy pod wskazanym portem jest właściwa płytka."],
      error: ["Instalacja przerwana", ""],
    };
    [heading, lead] = runtimeTitles[state.status] || ["Instalujemy bramkę", "Pozostaw bramkę włączoną, a radia podłączone."];
  }
  byId("page-title").textContent = heading;
  byId("page-description").textContent = lead;
  showProgress();
  content.replaceChildren(closed || submitted ? statusFields()
    : [startFields, radioFields, connectionFields, panelFields, reviewFields][step]());
  actions.replaceChildren();
  if (closed) return;
  if (submitted) {
    if (state.status === "done" || state.status === "error") actions.append(button("Zamknij instalator", closeWizard));
    if (state.status === "error" && state.canRetry) actions.append(button("Popraw ustawienia", retrySetup, "primary"));
    return;
  }
  const cancel = button("Anuluj", closeWizard, "secondary");
  cancel.disabled = working || state.status === "scanning";
  actions.append(group("action-navigation", step > 0 ? button("Wstecz", () => go(step - 1)) : null, cancel));
  const next = button(step === 4 ? "Zainstaluj bramkę" : "Dalej", null, "primary", "next");
  next.type = "submit";
  next.disabled = working || state.status === "scanning";
  actions.append(next);
}

function go(index) {
  step = index;
  showError("wizard-error", "");
  render();
  byId("page-title").focus();
  window.scrollTo(0, 0);
}

async function api(path, body) {
  const headers = {};
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch("/api/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  }).catch(() => {
    throw new Error("Brak połączenia z instalatorem. Sprawdź sieć i komunikaty w terminalu. Jeśli trwa wgrywanie, pozostaw płytki podłączone.");
  });
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error("Nie udało się odczytać odpowiedzi instalatora. Sprawdź jego stan w terminalu.");
  }
  if (!response.ok) {
    if (response.status === 401 && path !== "login") {
      forgetToken();
      submitted = false;
      step = 0;
      state = null;
      model.password = "";
      model.wifiPassword = "";
      byId("wizard").hidden = true;
      byId("welcome").hidden = false;
      showError("login-error", result.error || "Sesja wygasła. Wpisz nowy kod z terminala.");
      byId("code").focus();
    }
    throw new Error(result.error || "Instalator nie przyjął tego żądania.");
  }
  return result;
}

function forgetToken() {
  try {
    sessionStorage.removeItem(SESSION_NAME);
  } catch {
    // Pamięć sesji jest niedostępna.
  }
  token = "";
  clearTimeout(polling);
}

async function refresh() {
  clearTimeout(polling);
  const previous = state;
  state = await api("state");
  if (!model.iface) model.iface = state.defaultIface || state.interfaces[0]?.name || "";
  if (["installing", "flash", "done", "error"].includes(state.status) && (submitted || state.status !== "error" || !state.canRetry)) {
    if (!submitted) step = 4;
    submitted = true;
  }
  if (!previous || previous.status !== state.status || previous.flash?.id !== state.flash?.id ||
      previous.message !== state.message || previous.percent !== state.percent || state.status === "ready") {
    render();
    if (state.status === "error" && !submitted) showError("wizard-error", state.message);
    if (previous && previous.status !== state.status && submitted && state.status !== "installing") {
      byId("page-title").focus();
    }
  }
  if (["installing", "scanning", "flash"].includes(state.status)) {
    polling = setTimeout(() => refresh().catch((error) => {
      if (token) {
        showError("wizard-error", error.message);
        polling = setTimeout(resumePolling, 1800);
      }
    }), 1000);
  }
}

function resumePolling() {
  if (!token || closed) return;
  refresh().catch(() => { polling = setTimeout(resumePolling, 2200); });
}

async function scan(probe) {
  const buttonId = document.activeElement?.id;
  working = true;
  plannedPorts.clear();
  showError("wizard-error", "");
  render();
  try {
    await api("scan", { probe });
    await refresh();
  } catch (error) {
    showError("wizard-error", error.message);
  } finally {
    working = false;
    if (state) render();
    byId(buttonId)?.focus({ preventScroll: true });
  }
}

async function retrySetup() {
  if (working || state.status !== "error" || !state.canRetry) return;
  submitted = false;
  model.password = model.wifiPassword = model.threadPort = model.zigbeePort = "";
  flashWord = "";
  plannedPorts.clear();
  go(0);
  await scan(false);
}

async function beginInstall() {
  for (let index = 0; index < 4; index += 1) {
    if (!checkStep(index)) return;
  }
  if (working) return;
  working = true;
  render();
  try {
    await api("install", installOptions());
    model.password = "";
    model.wifiPassword = "";
    submitted = true;
    await refresh();
  } catch (error) {
    showError("wizard-error", error.message);
    if (submitted) resumePolling();
  } finally {
    working = false;
    if (state) render();
  }
}

async function confirmFlash(word) {
  if (working || state.status !== "flash" || (word !== "" && word !== "WGRYWAJ")) return;
  working = true;
  render();
  try {
    await api("confirm", { id: state.flash.id, word });
    flashWord = "";
    await refresh();
  } catch (error) {
    showError("wizard-error", error.message);
  } finally {
    working = false;
    if (state) render();
  }
}

async function closeWizard() {
  if (working) return;
  working = true;
  try {
    await api("close", {});
    forgetToken();
    model.password = "";
    model.wifiPassword = "";
    closed = true;
    submitted = false;
    render();
    byId("page-title").focus();
  } catch (error) {
    showError("wizard-error", error.message);
  } finally {
    working = false;
  }
}

async function enter() {
  await refresh();
  byId("welcome").hidden = true;
  byId("wizard").hidden = false;
  byId("page-title").focus();
}

byId("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = byId("code");
  const code = input.value.replace(/[ -]/g, "");
  const submit = event.currentTarget.querySelector("button");
  showError("login-error", "");
  if (!/^\d{12}$/.test(code)) {
    showError("login-error", "Wpisz 12 cyfr z terminala.");
    input.focus();
    return;
  }
  submit.disabled = true;
  try {
    const session = await api("login", { code });
    token = session.token;
    try {
      sessionStorage.setItem(SESSION_NAME, token);
    } catch {
      // Token pozostaje dostępny tylko do czasu zamknięcia lub odświeżenia karty.
    }
    input.value = "";
    await enter();
  } catch (error) {
    showError("login-error", error.message);
    input.focus();
  } finally {
    submit.disabled = false;
  }
});

byId("wizard-form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (submitted || closed || working || state.status === "scanning") return;
  showError("wizard-error", "");
  if (!checkStep(step)) return;
  if (step < steps.length - 1) go(step + 1);
  else void beginInstall();
});

if (token) enter().catch((error) => showError("login-error", error.message));
