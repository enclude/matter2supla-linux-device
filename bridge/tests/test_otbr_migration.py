# SPDX-FileCopyrightText: 2026 Zjawa.IT - Jarosław Zjawiński <kontakt@zjawa.it>
# SPDX-License-Identifier: GPL-2.0-or-later

import os
import subprocess
import sys
from pathlib import Path

import pytest


HELPER = Path(__file__).resolve().parents[2] / "host" / "lib-otbr-migration.py"
FIELDS = (
    "000300000f",  # kanał 15
    "01021234",
    "02080102030405060708",
    "0303747374",  # tst
    "0410" + "e1" * 16,
    "0510" + "e2" * 16,
    "0708fd00000000000001",
    "0c030001ff",
    "0e080000000000010000",
    "35060004001fffe0",
    "fa02aabb",  # nieznane pole zachowane w porównaniu
)
DATASET = "".join(FIELDS)
REORDERED = "".join(reversed(FIELDS))
DIFFERENT = DATASET.replace("e2" * 16, "e3" * 16)


def otbr(command, value="", *, env=None):
    return subprocess.run(
        [sys.executable, "-I", str(HELPER), command], input=value,
        capture_output=True, text=True, timeout=15, env=env,
    )


@pytest.fixture
def fake_otbr(tmp_path, monkeypatch):
    docker = tmp_path / "docker"
    docker.write_text(
        f"#!{sys.executable}\n" + r"""
import os
import sys
from pathlib import Path

state = Path(os.environ["OTBR_TEST_STATE"])
command = sys.argv[6:]
with (state / "argv").open("a") as log:
    print(" ".join(sys.argv[1:]), file=log)
assert sys.argv[1:6] == ["compose", "exec", "-T", "otbr", "ot-ctl"]
role = state / "role"
active = state / "active"
done = "Done\r\n"
missing = "Error 23: NotFound\r\n"
if not command:
    line = sys.stdin.readline().rstrip("\n")
    prefix = "dataset set active "
    if not line.startswith(prefix):
        sys.exit(1)
    if (state / "reject-write").exists():
        sys.stderr.write(line)
        sys.stdout.write("> Error 7: " + line + "\r\n> ")
    else:
        stored = state / "store-as"
        active.write_text(stored.read_text() if stored.exists() else line[len(prefix):])
        sys.stdout.write("> " + done + "> ")
    sys.stdout.flush()
    # Atrapa wymaga exit dopiero po wysłaniu potwierdzenia, tak jak ot-ctl.
    sys.exit(0 if sys.stdin.readline() == "exit\n" else 1)
if command == ["state"]:
    startup = state / "startup"
    current = role.read_text()
    if startup.exists():
        current, _, remaining = startup.read_text().partition("\n")
        if remaining:
            startup.write_text(remaining)
        else:
            startup.unlink()
    if current == "unavailable":
        sys.exit(1)
    sys.stdout.write(current + "\r\n" + done)
elif command == ["eui64"]:
    sys.stdout.buffer.write((state / "eui64").read_bytes())
elif command == ["log", "level"]:
    sys.stdout.write((state / "loglevel").read_text() + "\r\n" + done)
elif command[:1] == ["dataset"]:
    selected = state / command[1]
    sys.stdout.write(selected.read_text() + "\r\n" + done if selected.exists() else missing)
elif command in (["ifconfig", "up"], ["ifconfig", "down"]):
    sys.stdout.write(done)
elif command == ["thread", "stop"]:
    role.write_text("disabled")
    sys.stdout.write(done)
elif command == ["thread", "start"]:
    role.write_text("leader")
    after_start = state / "after-start"
    if after_start.exists():
        active.write_text(after_start.read_text())
    sys.stdout.write(done)
else:
    sys.stdout.write("Error 35: InvalidCommand\r\n")
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("OTBR_TEST_STATE", str(tmp_path))
    (tmp_path / "role").write_text("disabled")
    (tmp_path / "loglevel").write_text("3")
    return tmp_path


def otctl_calls(fake_otbr):
    return [call.partition("ot-ctl")[2].strip() for call in (fake_otbr / "argv").read_text().splitlines()]


def test_validate_outputs_only_normalized_hex():
    result = otbr("validate", DATASET.upper() + "\r\n")
    assert (result.returncode, result.stdout, result.stderr) == (0, DATASET + "\n", "")


def test_validate_accepts_mask_with_only_the_active_channel():
    dataset = DATASET.replace(FIELDS[9], "3506000400010000")
    result = otbr("validate", dataset + "\n")
    assert (result.returncode, result.stdout, result.stderr) == (0, dataset + "\n", "")


@pytest.mark.parametrize("value", [
    DATASET[:-1],
    DATASET[:-2],
    DATASET + FIELDS[2],
    DATASET.replace(FIELDS[4], ""),
    DATASET.replace(FIELDS[3], "0301ff"),
    DATASET.replace(FIELDS[3], "030100"),
    DATASET.replace(FIELDS[0], "000300000a"),
    DATASET.replace(FIELDS[1], "0102ffff"),
    DATASET.replace(FIELDS[2], "0208" + "00" * 8),
    DATASET.replace(FIELDS[6], "0708fe00000000000001"),
    DATASET.replace(FIELDS[7], "0c020001"),
    DATASET.replace(FIELDS[9], "350100"),
    DATASET.replace(FIELDS[9], "3506000400000000"),
    DATASET.replace(FIELDS[9], "3506000400008000"),
    DATASET + "33080000000000010000",
    DATASET + "fa" * 200,
    DATASET + "\nthread stop\n",
])
def test_validate_rejects_bad_dataset_without_echo(value):
    result = otbr("validate", value)
    assert result.returncode == 1
    assert not result.stdout
    assert "e2" * 16 not in result.stderr


@pytest.mark.parametrize("changed", [
    DIFFERENT,
    DATASET.removesuffix(FIELDS[-1]),
    DATASET.removesuffix(FIELDS[-1]) + "fa02bbbb",
    DATASET.replace(FIELDS[8], "0e080000000000020000"),
])
def test_compare_uses_every_tlv_value(changed):
    assert otbr("compare", DATASET + "\n" + REORDERED + "\n").returncode == 0
    result = otbr("compare", DATASET + "\n" + changed + "\n")
    assert result.returncode == 1
    assert not result.stdout
    assert "e2" * 16 not in result.stderr


@pytest.mark.parametrize("role", ["child", "router", "leader"])
def test_read_and_verify_confirm_dataset_and_role(fake_otbr, role):
    (fake_otbr / "role").write_text(role)
    (fake_otbr / "active").write_text(DATASET)
    result = otbr("read")
    assert (result.returncode, result.stdout, result.stderr) == (0, DATASET + "\n", "")
    assert otbr("verify", REORDERED + "\n").returncode == 0
    assert otbr("verify", DIFFERENT + "\n").returncode == 1
    assert "thread stop" not in (fake_otbr / "argv").read_text()


def test_verify_waits_for_otbr_and_attachment_with_read_only_commands(fake_otbr):
    (fake_otbr / "startup").write_text("unavailable\ndisabled\ndetached\n")
    (fake_otbr / "role").write_text("child")
    (fake_otbr / "active").write_text(DATASET)
    result = otbr("verify", REORDERED + "\n")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert otctl_calls(fake_otbr) == [
        "state", "state", "state", "state", "state", "log level", "dataset pending -x", "dataset active -x", "state",
    ]


def test_verify_rejects_attachment_loss_during_read(fake_otbr):
    (fake_otbr / "startup").write_text("child\nchild\ndetached\n")
    (fake_otbr / "active").write_text(DATASET)
    result = otbr("verify", DATASET + "\n")
    assert result.returncode == 1
    assert not result.stdout
    assert "utracił połączenie" in result.stderr


def test_eui64_waits_for_otbr_and_outputs_only_lowercase_hex(fake_otbr):
    (fake_otbr / "startup").write_text("unavailable\n")
    (fake_otbr / "eui64").write_bytes(b"> 0123ABCD4567EF89\r\nDone\r\n> ")
    result = otbr("eui64")
    assert (result.returncode, result.stdout, result.stderr) == (0, "0123abcd4567ef89\n", "")
    assert otctl_calls(fake_otbr) == ["state", "state", "eui64"]


@pytest.mark.parametrize("response", [
    b"0123ABCD4567EF8\r\nDone\r\n",
    b"0123ABCD4567EF890\r\nDone\r\n",
    b"0123ABCD4567EF8G\r\nDone\r\n",
    b"0123ABCD4567EF89\r\n",
    b"0123ABCD4567EF89\r\nError 7: InvalidArgs\r\n",
    b"0123ABCD4567EF89\r\nDone\r\nextra\r\n",
])
def test_eui64_rejects_bad_response_without_echo(fake_otbr, response):
    (fake_otbr / "eui64").write_bytes(response)
    result = otbr("eui64")
    assert result.returncode == 1
    assert not result.stdout
    assert "0123" not in result.stderr


def test_apply_sets_exact_dataset_on_stdin_then_starts_thread(fake_otbr):
    (fake_otbr / "store-as").write_text(REORDERED)
    result = otbr("apply", DATASET + "\n")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert (fake_otbr / "active").read_text() == REORDERED
    assert (fake_otbr / "role").read_text() == "leader"
    argv = (fake_otbr / "argv").read_text()
    assert "e2" * 16 not in argv
    assert "dataset init" not in argv
    commands = [
        "thread stop", "ifconfig down", "log level", "", "dataset active -x",
        "ifconfig up", "thread start",
    ]
    calls = otctl_calls(fake_otbr)
    stop = calls.index("thread stop")
    assert calls[stop:stop + len(commands)] == commands
    result = otbr("apply", DATASET + "\n")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert (fake_otbr / "argv").read_text().count("thread stop") == 1


@pytest.mark.parametrize("failed_step", ["reject-write", "store-as", "after-start"])
def test_apply_rejects_write_failure_or_different_readback(fake_otbr, failed_step):
    (fake_otbr / failed_step).write_text(DIFFERENT)
    result = otbr("apply", DATASET + "\n")
    assert result.returncode == 1
    assert not result.stdout
    assert "e2" * 16 not in result.stderr
    if failed_step != "after-start":
        assert (fake_otbr / "role").read_text() == "disabled"


@pytest.mark.parametrize("guard,value", [("loglevel", "5"), ("pending", DATASET), ("active", DIFFERENT)])
def test_apply_refuses_debug_pending_or_other_network(fake_otbr, guard, value):
    (fake_otbr / guard).write_text(value)
    result = otbr("apply", DATASET + "\n")
    assert result.returncode == 1
    assert not result.stdout
    argv = (fake_otbr / "argv").read_text()
    assert "thread stop" not in argv
    if guard == "loglevel":
        assert "dataset" not in argv


def test_read_refuses_detached_even_with_valid_dataset(fake_otbr):
    (fake_otbr / "role").write_text("detached")
    (fake_otbr / "active").write_text(DATASET)
    result = otbr("read")
    assert result.returncode == 1
    assert not result.stdout
    assert "dataset" not in (fake_otbr / "argv").read_text()
