"""Pruebas unitarias para parsing de APT y validación de appdrop-helper.sh."""

from __future__ import annotations

import subprocess
from pathlib import Path

from appdrop.core.system_update import (
    parse_autoremove_dry_run,
    parse_upgradable_output,
)


def test_parse_upgradable_output_english_and_spanish() -> None:
    sample = (
        "Listing...\n"
        "curl/resolute-updates,resolute-security 8.5.0-2ubuntu10.6 amd64 [upgradable from: 8.5.0-2ubuntu10.5]\n"
        "vim/resolute-updates 2:9.1.0-1 amd64 [actualizable desde: 2:9.0.1-1]\n"
        "WARNING: apt does not have a stable CLI interface.\n"
    )
    pkgs = parse_upgradable_output(sample)
    assert len(pkgs) == 2
    assert pkgs[0].name == "curl"
    assert pkgs[0].current_version == "8.5.0-2ubuntu10.5"
    assert pkgs[0].new_version == "8.5.0-2ubuntu10.6"
    assert pkgs[0].arch == "amd64"
    assert pkgs[1].name == "vim"
    assert pkgs[1].current_version == "2:9.0.1-1"


def test_parse_autoremove_dry_run() -> None:
    sample = (
        "Reading package lists...\n"
        "The following packages will be REMOVED:\n"
        "  libfprint-2-2 libfprint-2-tod1\n"
        "0 upgraded, 0 newly installed, 2 to remove and 0 not upgraded.\n"
        "Remv libfprint-2-2 [1:1.95.1+tod1-0ubuntu2]\n"
        "Remv libfprint-2-tod1 [1:1.95.1+tod1-0ubuntu2]\n"
    )
    assert parse_autoremove_dry_run(sample) == ["libfprint-2-2", "libfprint-2-tod1"]


def test_helper_rejects_invalid_actions_and_arguments() -> None:
    helper = Path(__file__).resolve().parents[1] / "scripts" / "appdrop-helper.sh"
    cases = [
        [],
        ["rm-rf"],
        ["install-deb", "relative.deb"],
        ["install-deb", "/tmp/not-a-deb.txt"],
        ["remove-deb", "bad;injection"],
        ["apt-update", "extra"],
    ]
    for args in cases:
        proc = subprocess.run(
            ["bash", str(helper), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"Helper aceptó argumentos inválidos: {args}"
