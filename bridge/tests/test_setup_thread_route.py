# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Konfiguracja trasy Thread w drzewie tymczasowym. Bez wywołań systemowych na hoście."""

import pytest

from test_host_scripts import REPO, Tree


@pytest.fixture
def pct(tmp_path):
    tree = Tree(tmp_path / "m2s")
    # Skrypt z instalacji ma stałe ścieżki. Zamień je wyłącznie w kopii uruchamianej w teście.
    script = (REPO / "host/setup-host.sh").read_text()
    tree.write("host/setup-host.sh", script.replace("/etc/", "$FAKE_ROOT/etc/").replace("/proc/", "$FAKE_ROOT/proc/"))
    tree.write("etc/systemd/network/eth0.network", "[Match]\nName=eth0\n[Network]\nIPv6AcceptRA = false\n")
    (tree.root / "etc/sysctl.d").mkdir()
    (tree.root / "proc/sys/net/ipv6/conf/eth0").mkdir(parents=True)
    for name, body in {
        "systemd-detect-virt": 'echo "${VIRT:-lxc}"',
        "sysctl": 'echo "sysctl $*" >> "$FAKE_LOG"; test "$1" = -p',
        "networkctl": 'echo "networkctl $*" >> "$FAKE_LOG"; echo "  Network File: $FAKE_ROOT/etc/systemd/network/eth0.network"',
    }.items():
        fake = tree.bin / name
        fake.write_text("#!/bin/sh\n" + body + "\n")
        fake.chmod(0o755)
    return tree


def test_pct_thread_install_then_update(pct):
    profile = "etc/systemd/network/eth0.network"
    before = pct.text(profile)
    dropin = pct.root / f"{profile}.d/90-matter2supla-thread.conf"
    for script, args in [("setup-host.sh", ["--box", "eth0"]), ("post-update.sh", [])]:
        result = pct.run(script, *args, env={"M2S_SYSTEMD_DIR": str(pct.root / "units")})
        assert result.returncode == 0, result.stderr
        assert pct.text(profile) == before
        assert "IPv6AcceptRA=yes" in dropin.read_text() and "UseRoutePrefix=yes" in dropin.read_text()
        assert "UseGateway=no" in dropin.read_text() and "UseDNS=no" in dropin.read_text()
        assert dropin.stat().st_mode & 0o777 == 0o644
        assert "net.ipv6.conf.eth0.accept_ra_defrtr = 0" in pct.text("etc/sysctl.d/60-otbr.conf")
        dropin.unlink()
    calls = pct.calls()
    assert calls.count(f"sysctl -p {pct.root}/etc/sysctl.d/60-otbr.conf") == 2
    assert "--system" not in calls and "networkctl reload" not in calls and "restart systemd-networkd" not in calls


@pytest.mark.parametrize("usb", [False, True])
def test_setup_kernel_only(pct, usb):
    args = [] if usb else ["--box"]
    result = pct.run("setup-host.sh", *args, "eth0", env={"VIRT": "none"})
    assert result.returncode == 0, result.stderr
    conf = pct.text("etc/sysctl.d/60-otbr.conf")
    assert "net.ipv6.conf.eth0.accept_ra_rt_info_max_plen = 64" in conf
    assert "net.ipv6.conf.eth0.accept_ra = 2" in conf
    assert ("net.ipv4.ip_forward = 1" in conf) == usb
    assert ("net.ipv6.conf.all.forwarding = 1" in conf) == usb
    assert not (pct.root / "etc/systemd/network/eth0.network.d").exists()
    assert "--system" not in pct.calls()


def test_setup_ignores_unknown_interface(pct):
    result = pct.run("setup-host.sh", "--box", "../eth0")
    assert result.returncode and not (pct.root / "etc/sysctl.d/60-otbr.conf").exists()
