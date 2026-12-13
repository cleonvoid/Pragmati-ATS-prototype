"""chore/proof-env-guard: the proof scripts refuse, before doing anything, when the running stack is not on the defaults they
expect (AI_SCORING=standin, DEMO_INSPECTOR=0), instead of failing later on something unrelated. Run with a fake `docker`
that answers `exec -T <service> printenv <VAR>` from FAKE_<service>_<VAR`, so no stack is needed.
Name keyword for `pytest -k`: proof_env.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROOFS_WITH_THE_GUARD = [f"{n:02d}" for n in (1, 2, 3, 5, 6, 7, 8, 9, 10, 14, 15)]
PROOFS_THAT_SET_THEIR_OWN_ENV = ["16", "deploy"]

FAKE_DOCKER = """#!/usr/bin/env bash
# Answers: docker compose ... exec -T <service> printenv <VAR>. FAKE_DOWN=1: the stack is not running. Anything else (ps): nothing.
[ "$1" = ps ] && exit 0
[ "${FAKE_DOWN:-}" = 1 ] && exit 1
case " $* " in *" psql "*) printf '%s\n' "${FAKE_PACK_ROWS:-0}"; exit 0 ;; esac  # row 20: demo-pack rows
var="${@: -1}"; service="${@: -3:1}"; name="FAKE_${service}_${var}"
[ -n "${!name+x}" ] || exit 1
printf '%s\n' "${!name}"
"""


def guard(tmp_path, **env):
    """Source the guard with the fake docker first on PATH. Returns the completed process (exit 0 + 'PASSED' if it let go)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "docker"
    fake.write_text(FAKE_DOCKER)
    fake.chmod(0o755)
    full = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", **env}
    return subprocess.run(["bash", "-c", "source scripts/require_proof_env.sh && echo PASSED"], cwd=ROOT, env=full,
                          capture_output=True, text=True, timeout=30)


DEFAULTS = {"FAKE_app_AI_SCORING": "standin", "FAKE_app_DEMO_INSPECTOR": "0", "FAKE_worker_AI_SCORING": "standin"}


def test_proof_env_defaults_pass(tmp_path):
    done = guard(tmp_path, **DEFAULTS)
    assert done.returncode == 0 and "PASSED" in done.stdout, done.stderr


@pytest.mark.parametrize("change, shown", [
    ({"FAKE_app_AI_SCORING": "sim", "FAKE_worker_AI_SCORING": "sim"}, "AI_SCORING=sim"),
    ({"FAKE_app_DEMO_INSPECTOR": "1"}, "DEMO_INSPECTOR=1"),
    ({"FAKE_worker_AI_SCORING": "sim"}, "worker AI_SCORING=sim"),
])
def test_proof_env_refuses_a_stack_off_the_defaults_and_says_what_it_has(tmp_path, change, shown):
    done = guard(tmp_path, **{**DEFAULTS, **change})
    assert done.returncode == 3 and "PASSED" not in done.stdout
    assert "Proofs need AI_SCORING=standin and DEMO_INSPECTOR=0 locally; you have" in done.stderr
    assert shown in done.stderr
    assert "scripts/fullapp_mode.sh proof" in done.stderr, "the refusal says how to switch"


def test_proof_env_refuses_when_the_stack_is_not_running(tmp_path):
    done = guard(tmp_path, FAKE_DOWN="1")
    assert done.returncode == 3 and "PASSED" not in done.stdout
    assert "scripts/fullapp_up.sh" in done.stderr


@pytest.mark.parametrize("n", PROOFS_WITH_THE_GUARD)
def test_proof_env_every_proof_checks_first(n):
    """Each proof sources the guard right after fullapp_env.sh, before anything that touches the stack."""
    lines = (ROOT / "scripts" / f"proof_{n}.sh").read_text().splitlines()
    sourced = [i for i, line in enumerate(lines) if re.match(r"source scripts/require_proof_env\.sh", line)]
    env_line = next(i for i, line in enumerate(lines) if line.startswith("source scripts/fullapp_env.sh"))
    assert sourced and sourced[0] == env_line + 1, f"proof_{n}.sh must source require_proof_env.sh right after fullapp_env.sh"


@pytest.mark.parametrize("n", PROOFS_THAT_SET_THEIR_OWN_ENV)
def test_proof_env_proofs_that_switch_env_themselves_do_not_check(n):
    assert "require_proof_env" not in (ROOT / "scripts" / f"proof_{n}.sh").read_text()


def test_proof_env_run_proofs_checks_before_the_loop_unless_only_self_switching_proofs():
    text = (ROOT / "scripts" / "run_proofs.sh").read_text()
    assert "require_proof_env.sh" in text and text.index("require_proof_env.sh") < text.index("scripts/proof_$n.sh")
    done = subprocess.run(["bash", "-n", "scripts/run_proofs.sh"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
