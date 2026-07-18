from __future__ import annotations

from pathlib import Path

import pytest

from inventory_reverse import cli


def test_cli_root_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="0"):
        cli.main(["--help"])
    assert "inventory-reverse" in capsys.readouterr().out


def test_cli_serve_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="0"):
        cli.main(["serve", "--help"])
    assert "--port" in capsys.readouterr().out


def test_cli_collect_once_help_does_not_expose_limit_nodes(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="0"):
        cli.main(["collect-once", "--help"])
    output = capsys.readouterr().out
    assert "--limit-nodes" not in output


def test_cli_smoke_rejects_without_env() -> None:
    with pytest.raises(SystemExit, match="RUN_REAL_SMOKE != 1"):
        cli.main(["smoke", "--category-re", "网球拍", "--limit-nodes", "1", "--page-size", "100"])


def test_cli_init_db_prints_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("INVENTORY_DB_PATH", str(tmp_path / "app.sqlite3"))
    exit_code = cli.main(["init-db"])
    assert exit_code == 0
    assert str(tmp_path / "app.sqlite3") in capsys.readouterr().out


def test_readme_no_run_dev_script() -> None:
    content = Path("README.md").read_text(encoding="utf-8")
    assert "run_dev.sh" not in content
