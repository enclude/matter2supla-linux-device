# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""`m2s-bridge set-thread-dataset -`: dataset ze standardowego wejścia (skrypty hosta nie podają sekretu
sieci w argumentach procesu, widocznych w /proc/*/cmdline)."""

import io

from m2s_bridge import cli


def test_set_thread_dataset_reads_stdin(monkeypatch):
    sent = []

    async def fake(url: str, dataset: str) -> None:
        sent.append(dataset)

    monkeypatch.setattr(cli, "_set_thread_dataset", fake)
    monkeypatch.setattr("sys.stdin", io.StringIO("0e08abcdef\n"))
    assert cli.main(["set-thread-dataset", "-"]) == 0
    assert sent == ["0e08abcdef"]
