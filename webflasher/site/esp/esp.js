// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Jeśli firmware bramki nie został jeszcze dołączony do obrazu strony, ukrywa przycisk i mówi o tym zamiast pokazywać błąd 404.
fetch("firmware/manifest-gateway.json")
  .then((response) => (response.ok ? response.json() : null))
  .then((manifest) => {
    const status = document.getElementById("gateway-status");
    if (!manifest) {
      document.getElementById("gateway-button").style.display = "none";
      status.textContent = "firmware bramki nie jest jeszcze opublikowany na tej stronie";
    } else if (manifest.version) {
      status.textContent = "wersja: " + manifest.version;
    }
  })
  .catch(() => {});
