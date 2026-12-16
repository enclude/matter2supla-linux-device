// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
// Tłumacze w przeglądarkach (Chrome, Edge) pomijają elementy z translate="no". Kod, adresy stron panelu i polecenia zostają
// dokładnie takie, jak w panelu bramki i w konsoli. Pomysł z dokumentacji Z2S Gateway.
function m2sBezTlumaczenia() {
  document.querySelectorAll("code, pre, kbd").forEach(function (el) {
    el.setAttribute("translate", "no");
    el.classList.add("notranslate");
  });
}
if (typeof document$ !== "undefined") {
  document$.subscribe(m2sBezTlumaczenia);   // Material for MkDocs: także po przejściu między stronami
} else {
  document.addEventListener("DOMContentLoaded", m2sBezTlumaczenia);
}
