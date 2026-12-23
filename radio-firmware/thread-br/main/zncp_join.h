// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#define ZNCP_JOIN_RESTARTS 5   // ponowień klucza sieci dla jednego urządzenia w jednym oknie parowania
#define ZNCP_JOIN_DEVICES 16   // urządzeń z ponowieniami w jednym oknie

/** Zadanie stosu, po zamknięciu sieci: zeruje liczniki ponowień. Przedłużenie otwartej sieci ich nie zeruje. */
void zncp_join_window_closed(void);
