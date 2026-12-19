// SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <stdbool.h>
#include <stdint.h>

// Anteny są dwie, więc próba zawsze wybiera przeciwną do ostatnio potwierdzonej.
typedef struct {
    bool saved_external;
    uint32_t id;
    int64_t deadline_ms;
} antenna_state_t;

static inline bool antenna_external(const antenna_state_t *state)
{
    return state->id ? !state->saved_external : state->saved_external;
}

static inline bool antenna_begin(antenna_state_t *state, uint32_t id, int64_t now_ms)
{
    if (!id || state->id) {
        return false;
    }
    state->id = id;
    state->deadline_ms = now_ms + 30000;
    return true;
}

static inline int antenna_seconds_left(const antenna_state_t *state, int64_t now_ms)
{
    if (!state->id || now_ms >= state->deadline_ms) {
        return 0;
    }
    return (int)((state->deadline_ms - now_ms + 999) / 1000);
}

static inline bool antenna_can_confirm(const antenna_state_t *state, uint32_t id, int64_t now_ms)
{
    return id == state->id && antenna_seconds_left(state, now_ms) > 0;
}

static inline void antenna_finish(antenna_state_t *state, bool saved)
{
    if (saved) {
        state->saved_external = antenna_external(state);
    }
    state->id = 0;
    state->deadline_ms = 0;
}
