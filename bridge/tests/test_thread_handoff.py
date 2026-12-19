# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Sieć z importu sprzed obsługi przekazania do pudełka w panelu."""

import pytest

from test_host_scripts import DATASET, Tree


@pytest.mark.parametrize("case", ["missing", "no_radio", "active", "new", "other", "pending", "symlink"])
def test_offer_legacy_thread_once(tmp_path, case):
    tree = Tree(tmp_path / "m2s")
    units = tmp_path / "units"
    units.mkdir()
    env = {"M2S_SYSTEMD_DIR": str(units)}
    identity = "MATTER_VENDOR_ID=123\nMATTER_FABRIC_ID=456\n"
    tree.write(".env", tree.text(".env") + identity)
    meta = identity if case != "other" else identity.replace("456", "457")
    tree.write("data/esp-import/import.env", meta + ("M2S_THREAD_HANDOFF=1\n" if case == "new" else ""))
    pending = tree.root / "config/esp-thread.txt"
    if case == "missing":
        (tree.root / "config/radios.json").unlink()
    elif case != "active":
        tree.write("config/radios.json", '{"thread_radio":null}')
    if case == "symlink":
        source = tree.root / "data/otbr/dataset-active.txt"
        source.unlink()
        source.symlink_to(tree.root / ".env")
    if case == "pending":
        pending.write_text("existing")
    result = tree.run("post-update.sh", env=env)
    assert result.returncode == 0, result.stderr
    assert DATASET not in result.stdout + result.stderr + tree.calls()
    if case in ("missing", "no_radio"):
        assert pending.read_text().strip() == DATASET
        assert pending.stat().st_mode & 0o777 == 0o600
        pending.unlink()
        assert tree.run("post-update.sh", env=env).returncode == 0
        assert not pending.exists()
    elif case == "pending":
        assert pending.read_text() == "existing"
    else:
        assert not pending.exists()
