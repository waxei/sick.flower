import sys

import pytest
from typer.testing import CliRunner

from app.cli import cli, main

runner = CliRunner()


def test_cli_help() -> None:
    result = runner.invoke(cli, ["--help"])

    assert result.exit_code == 0
    assert "import" in result.output


def test_cli_import_help() -> None:
    result = runner.invoke(cli, ["import", "--help"])

    assert result.exit_code == 0
    assert "JSONL" in result.output


def test_cli_import_requires_existing_file() -> None:
    result = runner.invoke(cli, ["import", "/definitely/not/here.jsonl"])

    assert result.exit_code != 0


def test_main_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["documents-cli", "--help"])

    with pytest.raises(SystemExit) as exc_info:
        main()

    assert exc_info.value.code == 0
