"""The entry point the image runs: `python -m main run <job>` exits with the CLI's code."""

import runpy

import pytest


def test_main_exits_with_the_cli_code(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.argv", ["main", "run", "no-such-job"])

    with pytest.raises(SystemExit) as exited:
        runpy.run_module("main", run_name="__main__")

    assert exited.value.code == 2
    assert "Unknown job" in capsys.readouterr().err
