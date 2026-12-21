# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

"""Przełączenie radia przez skrypt hosta w drzewie tymczasowym, bez usług i sprzętu."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


HOST = Path(__file__).resolve().parents[2] / "host"
SOURCES = (
    "switch-radio.sh", "lib-switch-radio.sh", "lib-safe-io.sh", "lib-thread-mode.sh",
    "lib-radio-box.sh", "lib-usb-flash.sh", "lib-radio-config.py",
)
PORTS = {role: f"/dev/m2s-test-{role}" for role in ("zigbee", "thread")}
ALIASES = {role: f"/dev/serial/by-id/m2s-test-{role}" for role in PORTS}
ZIGBEE = {
    "usb": "docker-compose.zigbee-ncp-usb.yml",
    "wifi": "docker-compose.zigbee-ncp.yml",
}
DATASET = "0e080000000000010000000300000f"
ENV_SECRET = "fikcyjny-sekret-dotenv"
WIFI_NAME = 'testowa "sieć"'
WIFI_PASS = 'fikcyjny-sekret-wifi $();'
RADIOS = '{"token": "fikcyjny-token-testowy"}\n'
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="potrzebny Bash")

# Prawdziwe funkcje wybierają port i interpretują .env. Atrapy dostarczają dane
# urządzeń, stan usług oraz wejście z terminala. Dziennik pomija treść potoków.
MOCK = r'''
cd "$DIR"
note() { printf '%s\n' "$*" >>"$DIR/trace"; }
unexpected() { note "nieoczekiwane: $1"; return 98; }
m2s_host_lock() { note lock; }
m2s_require_safe_layout() { [ "$PWD" = "$DIR" ]; }
m2s_root_only_dir() {
  [ "$1" = "$ROOT_BACKUP" ] && mkdir -m 700 -p -- "$1"
}

same_port() {
  local first="${1##*/}" second="${2##*/}"
  [ "$first" = "$second" ]
}

m2s_bridge_op() {
  local op="$1" path="$2"
  case "$path" in
    config/radios.json|data/zigbee/zigbee.db|"$Z_GUARD"|"$Z_READY") ;;
    *) unexpected bridge-path; return $? ;;
  esac
  case "$op" in
    exists) [ -f "$path" ] ;;
    read) note "read $path"; cat "$path" ;;
    write) note "write $path"; cat >"$path" ;;
    rm) note "rm $path"; rm -f -- "$path" ;;
    *) unexpected bridge-op ;;
  esac
}

env_mode() {
  conf show <"$1" | sed -n "s/^$ROLE=//p"
}

docker() {
  if [ "$*" = "ps -q --filter name=^otbr\$" ]; then
    [ ! -e service-otbr ] || printf '%s\n' otbr
    return 0
  fi
  [ "$1" = compose ] || { unexpected docker; return $?; }
  shift
  local env_file=.env
  case "${1:-}" in
    --env-file) env_file="$2"; shift 2 ;;
    --profile) [ "$2" = usb-thread ] || return 98; shift 2 ;;
  esac
  case "$*" in
    'config -q')
      conf show <"$env_file" >/dev/null
      if [ "$env_file" != .env ]; then
        note config-next
        [ "$FAIL" != config ]
      fi
      ;;
    'ps -q --status running '*)
      local service="${*: -1}"
      [ ! -e "service-$service" ] || printf '%s\n' "$service"
      ;;
    'exec -T bridge m2s-bridge radio-transfer --help') [ -e service-bridge ] ;;
    'pull otbr') [ "$(env_mode "$env_file")" = usb ] && note pull-otbr ;;
    'stop bridge'|'stop otbr')
      note "$*"
      rm -f -- "service-$2"
      ;;
    'up -d --no-deps --no-build --pull never bridge')
      local mode
      mode="$(env_mode .env)" || return
      note "up bridge $mode"
      touch service-bridge
      if [ "$ROLE" = zigbee ] && [ -f "$Z_GUARD" ]; then
        if [ "$FAIL" != ready ] || [ "$mode" = "$START" ]; then
          printf '{"via":"%s"}\n' "$mode" >"$Z_READY"
        fi
      fi
      ;;
    'up -d --no-deps --no-build --pull never otbr')
      [ "$(env_mode .env)" = usb ] || return 98
      note 'up otbr'
      mkdir -m 700 -p data/otbr
      touch service-otbr
      ;;
    *) unexpected docker-command ;;
  esac
}

require_input() {
  local expected="$1" received
  received="$(cat)"
  [ "$received" = "$expected" ] || unexpected stdin
}

box_identity() { printf 'id=%s\nfingerprint=%s\n' "$CHIP" "$PIN"; }

live() {
  [ -f service-bridge ] || { unexpected live-bridge; return $?; }
  note "live $1"
  case "$1" in
    zigbee-id|thread-id)
      [ "$START" = wifi ] || [ "$ROLE" = zigbee ] || return 1
      box_identity
      ;;
    thread-read) printf '%s\n' "$DATASET" ;;
    thread-source) require_input "$CHIP"$'\n'"$PIN" && printf '%s\n' "$DATASET" ;;
    thread-route) [ "$ROLE" = thread ] && [ "$(env_mode .env)" = wifi ] ;;
    matter-before) printf '[4,7]\n' ;;
    matter-after)
      require_input '[4,7]' || return
      [ "$FAIL" != matter ] || [ "$(env_mode .env)" = "$START" ]
      ;;
    *) unexpected live-command ;;
  esac
}

offline() {
  [ ! -e service-bridge ] || { unexpected offline-bridge; return $?; }
  note "offline $*"
  case "$*" in
    'zigbee-checkpoint --arm') printf '%s\n' "$RADIOS" >"$Z_GUARD" ;;
    'zigbee-checkpoint')
      [ -s "$Z_GUARD" ] && [ "$(env_mode .env)" = "$START" ] || return 98
      [ "$FAIL" != checkpoint ] || return 41
      printf '%s\n' "$RADIOS" >"$Z_GUARD"
      ;;
    'set-thread-dataset -') require_input "$DATASET" ;;
    'radio-transfer thread-id') box_identity ;;
    'radio-transfer thread-source')
      require_input "$CHIP"$'\n'"$PIN" || return
      [ "$FAIL" != stale ] || return 77
      printf '%s\n' "$DATASET" ;;
    'radio-transfer thread-usb')
      require_input "$CHIP"$'\n'"$PIN"$'\n'"$DATASET" || return
      printf '{"mode":"usb"}\n' >config/radios.json
      ;;
    'radio-transfer thread-wifi')
      require_input "$CHIP"$'\n'"$PIN"$'\n'"$IP"$'\n'"$DATASET" || return
      printf '{"mode":"wifi"}\n' >config/radios.json
      ;;
    'radio-transfer thread-read') printf '%s\n' "$DATASET" ;;
    *) unexpected offline-command ;;
  esac
}

otbr() {
  note "otbr $1"
  case "$1" in
    read|eui64)
      [ -f service-otbr ] || return 98
      if [ "$1" = read ]; then echo "$DATASET"; else echo "$EUI64"; fi
      ;;
    validate) require_input "$DATASET" && echo "$DATASET" ;;
    apply)
      [ -f service-otbr ] && require_input "$DATASET" || return 98
      printf '%s\n' "$DATASET" >data/otbr/fake-active
      ;;
    verify) [ -f service-otbr ] && require_input "$DATASET" ;;
    compare)
      local input
      input="$(cat)"
      [ "$input" = "$DATASET"$'\n'"$DATASET" ] ;;
    *) unexpected otbr-command ;;
  esac
}

m2s_radio() {
  local op="$1" target="${2:-}" port
  note "radio $op $target"
  case "$op" in
    scan)
      for port in "$ZIGBEE_PORT" "$THREAD_PORT"; do
        printf '%s\t/dev/serial/by-id/%s\t1a86:7523\tESP-test\tesp\t%s\t-\n' \
          "$port" "${port##*/}" "$BUSY"
      done
      return 0
      ;;
    usb-resolve) [ "$target" = "$IDENTITY_TEST" ] || return 98; echo "$TEST_PORT"; return 0 ;;
    validate-wifi)
      [ "$#" = 1 ] && require_input "$WIFI_NAME_TEST"$'\n'"$WIFI_PASS_TEST"
      return
      ;;
  esac
  same_port "$target" "$TEST_PORT" || { unexpected opening-wrong-port; return $?; }
  case "$op" in
    usb-identity) echo "$IDENTITY_TEST"; return ;;
    check)
      [ "$START" != usb ] || [ ! -e service-bridge ] || return 98
      [ "$ROLE" != thread ] || [ ! -e service-otbr ] || return 98
      return 0
      ;;
  esac
  # Operacje otwierające port wolno wykonać dopiero po zatrzymaniu usługi.
  [ ! -e service-bridge ] && [ ! -e service-otbr ] || { unexpected opening-busy-port; return $?; }
  case "$op" in
    probe)
      if [ "$ROLE" = zigbee ]; then
        printf 'firmware=zigbee-ncp\nclaimed=1\n'
      elif [ "$START" = wifi ]; then
        printf 'firmware=thread-br\nclaimed=1\n'
      else
        printf 'firmware=thread-br\nclaimed=0\n'
      fi
      if [ "$FAIL" = box ]; then printf 'id=ffffffffffff\nfingerprint=%s\n' "$PIN"; else box_identity; fi
      ;;
    rcp|rcp-identity)
      printf 'firmware=ot_rcp\neui64=%s\n' "$RCP_EUI64"
      ;;
    wifi)
      [ "$#" = 4 ] && [ "$3" = "$CHIP" ] && [ "$4" = "$PIN" ] || return 98
      require_input "$WIFI_NAME_TEST"$'\n'"$WIFI_PASS_TEST" || return
      box_identity
      printf 'wifi=connected\nip=%s\n' "$IP"
      ;;
    *) unexpected radio-command ;;
  esac
}

m2s_usb_migrate_flash() {
  local port="$1" kind="$2" identity="$3" backup="$4" answer
  same_port "$port" "$TEST_PORT" && [ "$identity" = "$IDENTITY_TEST" ] || return 98
  [ ! -e service-bridge ] && [ ! -e service-otbr ] || return 98
  case "$kind" in
    ot_rcp) [ "$5" = "$CHIP" ] && [ "$(env_mode .env)" = wifi ] || return 98 ;;
    thread-br) [ "$5" = "$EUI64" ] && [ "$(env_mode .env)" = wifi ] || return 98 ;;
    *) unexpected flash-kind; return $? ;;
  esac
  IFS= read -r answer <&3 && [ "$answer" = KOPIUJ ] || return 4
  note "flash backup $kind"
  mkdir -m 700 "$backup"
  printf '{"mac":"%s","eui64":"%s"}\n' "$CHIP" "$EUI64" >"$backup/flash.json"
  touch "$backup/before.bin"
  IFS= read -r answer <&3 && [ "$answer" = WGRYWAJ ] || return 4
  note "flash write $kind"
  touch "$backup/write-started"
  M2S_USB_FLASH_PORT="$port"
}

m2s_usb_restore_flash() {
  local answer
  same_port "$1" "$TEST_PORT" && [ "$2" = "$IDENTITY_TEST" ] && [ -f "$3/before.bin" ] || return 98
  [ ! -e service-bridge ] && [ ! -e service-otbr ] && [ "$(env_mode .env)" = wifi ] || return 98
  IFS= read -r answer <&3 && [ "$answer" = ODTWARZAJ ] || return 4
  note 'flash restore'
}

sysctl() {
  case "$1" in
    -n) if [ -e kernel-changed ]; then echo 1; else echo 0; fi ;;
    -w) note 'sysctl restore'; note "set $2"; [ "$FAIL" != kernel ] ;;
    *) unexpected sysctl ;;
  esac
}

# Jedna próba wystarcza do deterministycznego wyniku atrap.
wait_for() { shift; "$@" || die "Brak potwierdzenia w kroku $1."; }
'''

BACKUP = r'''
[ "$M2S_BACKUP_KIND" = radio ] || exit 98
printf 'backup\n' >>trace
mkdir -p "$M2S_BACKUP_DIR"
cp .env "$M2S_BACKUP_DIR/host.env"
'''

SETUP = r'''
printf 'setup %s\n' "$*" >>trace
touch kernel-changed
case "$*" in
  eth0) printf 'zaktualizowany\n' >fake-etc/sysctl.d/60-otbr.conf ;;
  '--box eth0') rm -f fake-etc/sysctl.d/60-otbr.conf ;;
  *) exit 98 ;;
esac
'''


def replace_once(text: str, original: str, test_value: str) -> str:
    assert text.count(original) == 1, original
    return text.replace(original, test_value, 1)


class SwitchTree:
    def __init__(self, root: Path, role: str, source: str):
        self.root = root
        self.role = role
        self.source = source
        self.target = "wifi" if source == "usb" else "usb"
        self.safe_bin = root / "bin"
        self.safe_bin.mkdir(parents=True)
        for command in ("cat", "chmod", "cmp", "cp", "date", "dirname", "find", "mkdir",
                        "mktemp", "mv", "rm", "sed", "stat", "touch", "tr"):
            path = shutil.which(command)
            assert path, command
            (self.safe_bin / command).symlink_to(path)
        (self.safe_bin / "python3").symlink_to(sys.executable)

        for filename in SOURCES:
            path = HOST / filename
            content = path.read_text()
            if filename == "switch-radio.sh":
                source_line = ". host/lib-switch-radio.sh\n"
                content = replace_once(content, source_line, source_line + ". host/mock.sh\n")
                content = replace_once(content, '[ "$EUID" = 0 ]', "true")
                content = replace_once(content, "exec 3<>/dev/tty", "exec 3<tty-input 4>tty-output")
            if filename == "lib-switch-radio.sh":
                content = replace_once(content, "ROOT_BACKUP=/var/backups/matter2supla-radio",
                                       'ROOT_BACKUP="$DIR/private-backups"')
                content = replace_once(content, "[ -c /dev/net/tun ]", "[ -f fake-tun ]")
                content = replace_once(content, "/etc/sysctl.d/60-otbr.conf",
                                       "$DIR/fake-etc/sysctl.d/60-otbr.conf")
                content = replace_once(content, "/etc/systemd/network/",
                                       "$DIR/fake-etc/systemd/network/")
                content = replace_once(content, " = 0:1 ]", ' = "$EUID:1" ]')
            # fd 3 nadal jest źródłem zgody, komunikaty zapisujemy oddzielnie.
            if filename in ("switch-radio.sh", "lib-switch-radio.sh"):
                content = content.replace(">&3", ">&4")
            self.write(f"host/{filename}", content)
        self.write("host/mock.sh", MOCK)
        self.write("host/backup.sh", f"#!{BASH}\nset -euo pipefail\n" + BACKUP).chmod(0o700)
        self.write("host/setup-host.sh", f"#!{BASH}\nset -euo pipefail\n" + SETUP).chmod(0o700)

        zigbee_mode = source if role == "zigbee" else "usb"
        thread_mode = source if role == "thread" else "wifi"
        self.original_env = (
            f"export COMPOSE_FILE = 'docker-compose.yml:./{ZIGBEE[zigbee_mode]}:"
            f"docker-compose.bluetooth.yml' # dodatki\r\n"
            f"COMPOSE_PROFILES='tools{',usb-thread' if thread_mode == 'usb' else ''}' # profil\r\n"
            "INFRA_IF=eth0\r\n"
            f"RCP_DEVICE='{ALIASES['thread'] if thread_mode == 'usb' else '/dev/thread-rcp'}'\r\n"
            f"ZIGBEE_DEVICE='{ALIASES['zigbee'] if zigbee_mode == 'usb' else '/dev/zigbee'}'\r\n"
            f'RCP_BAUDRATE="{460800 if thread_mode == "usb" else 115200}"\r\n'
            f"PASSWORD='{ENV_SECRET}\r\nCOMPOSE_PROFILES=to-jest-wartość-sekretu'"
        ).encode()
        self.env_file = root / ".env"
        self.env_file.write_bytes(self.original_env)
        self.env_file.chmod(0o600)
        self.write("config/radios.json", RADIOS)
        self.write("data/zigbee/zigbee.db", "baza\n")
        self.write("data/otbr/old-state", "poprzedni stan\n")
        self.write("fake-etc/sysctl.d/60-otbr.conf", "poprzednie ustawienia\n")
        for marker in ("fake-tun", "service-bridge", "service-matter-server"):
            (root / marker).touch()
        if thread_mode == "usb":
            (root / "service-otbr").touch()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    @property
    def trace(self) -> list[str]:
        path = self.root / "trace"
        return path.read_text().splitlines() if path.exists() else []

    @property
    def backups(self) -> Path:
        return self.root / "private-backups"

    @property
    def active(self) -> Path:
        return self.backups / "active"

    @property
    def work(self) -> Path:
        work, = (path for path in self.backups.iterdir() if path.is_dir())
        return work

    def change(self, **options) -> subprocess.CompletedProcess:
        answer = "PRZELACZ\n"
        if self.role == "thread":
            if self.target == "wifi":
                answer += f"{WIFI_NAME}\n{WIFI_PASS}\n"
            answer += "KOPIUJ\nWGRYWAJ\n"
        args = [f"--radio={self.role}", f"--to={self.target}"]
        if self.source == "wifi":
            args.append(f"--port={PORTS[self.role]}")
        return self.run(*args, **{"answer": answer, **options})

    def run(self, *args: str, answer: str = "", fail: str = "", busy: bool = False,
            rcp_eui64: str = "0011223344556677") -> subprocess.CompletedProcess:
        self.write("tty-input", answer)
        self.write("tty-output", "")
        env = {
            "PATH": str(self.safe_bin), "LANG": "C.UTF-8",
            "ROLE": self.role, "START": self.source,
            "ZIGBEE_PORT": PORTS["zigbee"], "THREAD_PORT": PORTS["thread"],
            "TEST_PORT": PORTS[self.role], "BUSY": str(int(busy)),
            "DATASET": DATASET, "CHIP": "aabbccddeeff", "PIN": "c" * 64,
            "IDENTITY_TEST": "a" * 64, "EUI64": "0011223344556677", "RCP_EUI64": rcp_eui64,
            "RADIOS": RADIOS.rstrip(), "IP": "192.0.2.2",
            "WIFI_NAME_TEST": WIFI_NAME, "WIFI_PASS_TEST": WIFI_PASS, "FAIL": fail,
        }
        result = subprocess.run(
            [BASH, "host/switch-radio.sh", *args], cwd=self.root, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
            text=True, timeout=10,
        )
        output = result.stdout + result.stderr + (self.root / "tty-output").read_text()
        observed = output + "\n".join(self.trace)
        for secret in (ENV_SECRET, WIFI_NAME, WIFI_PASS, DATASET, "fikcyjny-token-testowy"):
            assert secret not in observed
        assert not any(line.startswith("nieoczekiwane:") for line in self.trace), self.trace
        return result

    def ordered(self, *events: str) -> None:
        index = 0
        calls = self.trace
        for event in events:
            assert event in calls[index:], (event, calls)
            index = calls.index(event, index) + 1

    def assert_env(self, mode: str) -> None:
        expected = self.original_env
        if mode != self.source:
            if self.role == "zigbee":
                expected = expected.replace(ZIGBEE[self.source].encode(), ZIGBEE[mode].encode())
                if mode == "usb":
                    expected = expected.replace(b"'/dev/zigbee'", f"'{ALIASES['zigbee']}'".encode())
            elif mode == "usb":
                expected = (expected.replace(b"'tools'", b"'tools,usb-thread'")
                            .replace(b"'/dev/thread-rcp'", f"'{ALIASES['thread']}'".encode())
                            .replace(b'"115200"', b'"460800"'))
            else:
                expected = expected.replace(b"'tools,usb-thread'", b"'tools'")
        assert self.env_file.read_bytes() == expected
        assert self.env_file.stat().st_mode & 0o777 == 0o600

    def assert_bridge_restored(self) -> None:
        self.assert_env(self.source)
        assert not self.active.exists()
        assert (self.root / "service-bridge").exists()
        assert (self.root / "config/radios.json").read_text() == RADIOS
        assert (self.work / "phase").read_text() == "restored\n"


@pytest.mark.parametrize("source", ["wifi", "usb"])
def test_zigbee_changes_only_its_transport(tmp_path, source):
    tree = SwitchTree(tmp_path, "zigbee", source)
    result = tree.change()
    assert result.returncode == 0, (result.stderr, tree.trace)
    tree.assert_env(tree.target)
    tree.ordered(
        "lock", "live zigbee-id", "config-next", "backup", "stop bridge",
        "offline zigbee-checkpoint --arm", "offline zigbee-checkpoint",
        f"radio probe {PORTS['zigbee']}", f"up bridge {tree.target}",
        "rm data/zigbee/transport-ready.json", "rm data/zigbee/transport-guard.json",
    )
    assert not any(event.startswith(("flash ", "setup ", "stop otbr")) for event in tree.trace)
    assert (tree.work / "before").read_bytes() == tree.original_env
    assert (tree.work / "host/host.env").read_bytes() == tree.original_env
    assert (tree.work / "phase").read_text() == "done\n"
    assert not tree.active.exists()
    assert (tree.root / "config/radios.json").read_text() == RADIOS
    assert (tree.root / "data/zigbee/zigbee.db").read_text() == "baza\n"


@pytest.mark.parametrize("source", ["wifi", "usb"])
def test_thread_changes_firmware_and_checks_dataset_and_matter(tmp_path, source):
    tree = SwitchTree(tmp_path, "thread", source)
    result = tree.change()
    assert result.returncode == 0, (result.stderr, tree.trace)
    tree.assert_env(tree.target)
    if source == "wifi":
        tree.ordered(
            "pull-otbr", "live matter-before", "backup", "live matter-after", "live thread-source", "stop bridge",
            "offline radio-transfer thread-source",
            f"radio probe {PORTS['thread']}", "setup eth0", "flash backup ot_rcp",
            "flash write ot_rcp", "up otbr", "otbr apply", "offline set-thread-dataset -",
            "offline radio-transfer thread-usb", "up bridge usb", "otbr verify", "live matter-after",
        )
        assert (tree.root / "data/otbr/fake-active").read_text() == DATASET + "\n"
        saved = tree.work / "otbr-before/old-state"
        assert saved.read_text() == "poprzedni stan\n"
    else:
        tree.ordered("radio validate-wifi ", "stop bridge")
        tree.ordered("otbr eui64", "stop otbr")
        tree.ordered(
            "live matter-before", "backup", "live matter-after", "otbr read",
            "stop bridge", "stop otbr", f"radio rcp-identity {PORTS['thread']}",
            "setup --box eth0", "flash backup thread-br", "flash write thread-br",
            f"radio wifi {PORTS['thread']}", "offline radio-transfer thread-wifi",
            "offline radio-transfer thread-read", "up bridge wifi",
            "live thread-route", "live matter-after",
        )
        tree.ordered("offline radio-transfer thread-wifi", "otbr compare", "up bridge wifi")
        assert not (tree.root / "service-otbr").exists()
    assert (tree.work / "phase").read_text() == "done\n"
    assert not tree.active.exists()


@pytest.mark.parametrize(("fail", "changed"), [("checkpoint", False), ("box", False), ("ready", True)])
def test_zigbee_restores_source_after_failure(tmp_path, fail, changed):
    tree = SwitchTree(tmp_path, "zigbee", "wifi")
    assert tree.change(fail=fail).returncode != 0
    tree.assert_bridge_restored()
    assert ("up bridge usb" in tree.trace) == changed
    tree.ordered("stop bridge", "offline zigbee-checkpoint --arm", "offline zigbee-checkpoint",
                 "up bridge wifi", "rm data/zigbee/transport-guard.json")
    assert not (tree.root / "data/zigbee/transport-ready.json").exists()


@pytest.mark.parametrize("source", ["wifi", "usb"])
def test_thread_recovers_after_failure_after_flash(tmp_path, source):
    tree = SwitchTree(tmp_path, "thread", source)
    result = tree.change(fail="matter")
    assert result.returncode != 0
    assert "--recover" in result.stderr
    tree.assert_env(tree.target)
    assert tree.active.exists()
    assert "flash restore" not in tree.trace

    result = tree.run("--recover", answer="\n")
    assert result.returncode == 0
    assert tree.active.exists()
    tree.assert_env(tree.target)
    assert "flash restore" not in tree.trace

    result = tree.run("--recover", answer="WROC\nODTWARZAJ\n")
    assert result.returncode == 0, (result.stderr, tree.trace)
    tree.assert_bridge_restored()
    tree.ordered(f"up bridge {tree.target}", "live matter-after",
                 "stop bridge", "stop otbr", "flash restore", "sysctl restore",
                 f"up bridge {source}", "live matter-after")
    assert (tree.root / "data/otbr/old-state").read_text() == "poprzedni stan\n"
    assert (tree.root / "fake-etc/sysctl.d/60-otbr.conf").read_text() == "poprzednie ustawienia\n"


def test_thread_refuses_eui64_mismatch(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "usb")
    result = tree.change(rcp_eui64="8899aabbccddeeff")
    assert result.returncode != 0
    tree.ordered("otbr eui64", "stop otbr", f"radio rcp-identity {PORTS['thread']}")
    assert tree.active.exists() and "up otbr" not in tree.trace
    # Po ponownym podłączeniu właściwego radia można już bezpiecznie uruchomić OTBR.
    result = tree.run("--recover", answer="WROC\n")
    assert result.returncode == 0, (result.stderr, tree.trace)
    tree.assert_bridge_restored()
    assert not any(event.startswith(("flash ", "setup ")) for event in tree.trace)


def test_thread_can_refuse_firmware_write_after_the_flash_backup(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "wifi")
    assert tree.change(answer="PRZELACZ\nKOPIUJ\n\n").returncode != 0
    tree.assert_bridge_restored()
    assert "flash backup ot_rcp" in tree.trace
    assert not any(event.startswith("flash write") for event in tree.trace)
    assert (tree.work / "flash/before.bin").is_file()


def test_plan_scans_without_opening_port_or_writing(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "wifi")
    result = tree.run("--plan", "--radio=thread", f"--port={ALIASES['thread']}", busy=True)
    assert result.returncode == 0, result.stderr
    assert PORTS["thread"] in result.stdout
    assert tree.trace == ["radio scan "]
    tree.assert_env("wifi")
    assert not tree.backups.exists()


@pytest.mark.parametrize("reason", ["cancel", "busy", "other-port", "invalid-env", "invalid-compose"])
def test_refuses_to_change_before_copying_or_stopping_services(tmp_path, reason):
    source = "usb" if reason == "other-port" else "wifi"
    tree = SwitchTree(tmp_path, "zigbee", source)
    if reason == "other-port":
        result = tree.run("--radio=zigbee", "--to=wifi", f"--port={PORTS['thread']}")
    elif reason == "invalid-env":
        invalid = tree.original_env + b"\r\nCOMPOSE_PROFILES=tools"
        tree.env_file.write_bytes(invalid)
        result = tree.change()
        assert "Powtórzony klucz COMPOSE_PROFILES" in result.stderr
        assert tree.env_file.read_bytes() == invalid
    else:
        options = {
            "cancel": {"answer": "\n"},
            "busy": {"busy": True},
            "invalid-compose": {"fail": "config"},
        }
        result = tree.change(**options[reason])
    assert (result.returncode == 0) == (reason == "cancel")
    if reason != "invalid-env":
        tree.assert_env(source)
    assert not any(event == "backup" or event.startswith(("stop ", "up ", "flash "))
                   for event in tree.trace)
    assert not tree.active.exists()


def test_thread_rechecks_source_before_flash(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "wifi")
    result = tree.change(fail="stale")
    assert result.returncode != 0
    tree.assert_bridge_restored()
    assert not any(line.startswith(("flash ", "setup ")) for line in tree.trace)


def test_rcp_baud_must_match_before_services_stop(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "usb")
    tree.env_file.write_bytes(tree.original_env.replace(b'"460800"', b'"115200"'))
    result = tree.change()
    assert result.returncode != 0 and "RCP_BAUDRATE" in result.stderr
    assert "stop bridge" not in tree.trace and not tree.active.exists()


def test_restore_network_starts_service_even_with_read_only_kernel(tmp_path):
    tree = SwitchTree(tmp_path, "thread", "usb")
    assert tree.change(fail="matter").returncode != 0
    result = tree.run("--recover", answer="WROC\nODTWARZAJ\n", fail="kernel")
    assert result.returncode != 0 and tree.active.exists()
    assert "up bridge usb" in tree.trace and "Usługi wznowione" in result.stderr
    assert not any("forwarding=" in entry or "ip_forward=" in entry for entry in tree.trace)
    assert tree.run("--recover", answer="WROC\n").returncode == 0
    assert tree.trace.count("flash restore") == 1
    tree.assert_bridge_restored()
