"""Entry-point registration proven from a built and installed wheel."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def _venv_python(venv: Path) -> Path:
    candidate = venv / "bin" / "python"
    if candidate.exists():
        return candidate
    return venv / "Scripts" / "python.exe"


def test_installed_wheel_registers_entrypoint(tmp_path: Path):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is required to install the built wheel")

    dist = tmp_path / "dist"
    build = subprocess.run([uv, "build", "--wheel", "--out-dir", str(dist)], cwd=ROOT,
                           capture_output=True, text=True, timeout=300)
    assert build.returncode == 0, build.stderr
    wheels = sorted(dist.glob("*.whl"))
    assert len(wheels) == 1

    venv = tmp_path / "venv"
    created = subprocess.run([uv, "venv", str(venv)], capture_output=True, text=True, timeout=120)
    assert created.returncode == 0, created.stderr

    installed = subprocess.run(
        [uv, "pip", "install", "--python", str(_venv_python(venv)), str(wheels[0])],
        capture_output=True, text=True, timeout=600,
    )
    assert installed.returncode == 0, installed.stderr

    result = subprocess.run(
        [str(_venv_python(venv).parent / "vex"), "--json", "init",
         str(tmp_path / "wheel-vault"), "--vault-id", "vault_wheel_entrypoint"],
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["result"]["vault_id"] == "vault_wheel_entrypoint"
    assert Path(payload["result"]["root"]).is_dir()