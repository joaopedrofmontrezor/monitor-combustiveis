from pathlib import Path
from typing import Any

import pytest

from monitor import cli
from monitor.cli import main
from monitor.config import load_config
from monitor.download import DownloadSummary
from monitor.load import LoadError, LoadSummary
from monitor.report import Report, ReportError
from monitor.transform import TransformError

COMMANDS = ["download", "load", "transform", "export", "run"]


def test_help_lists_commands_in_portuguese(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])

    output = capsys.readouterr().out
    assert exit_info.value.code == 0
    listed = [line.split()[0] for line in output.splitlines() if line.startswith("    ")]
    assert listed == COMMANDS
    assert output.startswith("uso: monitor")
    assert "opções:" in output
    assert "roda as quatro etapas em sequência" in output


@pytest.mark.parametrize("command", ["export", "run"])
def test_command_not_implemented_warns_and_fails(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command]) == 1
    assert f"'{command}' ainda não foi implementado" in capsys.readouterr().err


@pytest.mark.parametrize("command", COMMANDS)
def test_command_help_is_in_portuguese(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([command, "--help"])

    output = capsys.readouterr().out
    assert exit_info.value.code == 0
    assert output.startswith(f"uso: monitor {command}")
    assert "mostra esta ajuda e sai" in output


def test_no_command_shows_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "comandos:" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["invalido"], ["--invalida"], ["download", "--invalida"]])
def test_invalid_usage_fails_in_portuguese(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)

    error = capsys.readouterr().err
    assert exit_info.value.code == 2
    assert "erro: comando ou opção inválida" in error
    assert "invalid choice" not in error
    assert "unrecognized" not in error


def fake_download(monkeypatch: pytest.MonkeyPatch, result: DownloadSummary | BaseException) -> list:
    """Troca o download por um resultado pronto e devolve as chamadas recebidas."""
    calls = []

    def fake(files: Any, raw_dir: Path, *, force: bool) -> DownloadSummary:
        calls.append((len(files), raw_dir, force))
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(cli, "download_files", fake)
    return calls


@pytest.mark.parametrize(
    ("argv", "force"), [(["download"], False), (["download", "--force"], True)]
)
def test_download_uses_config_and_prints_summary(
    argv: list[str],
    force: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = fake_download(monkeypatch, DownloadSummary(downloaded=["a.csv"], skipped=["b.csv"]))

    assert main(argv) == 0
    assert calls == [(24, cli.RAW_DIR, force)]
    captured = capsys.readouterr()
    assert "Baixados: 1 | Pulados: 1 | Com erro: 0" in captured.out
    assert captured.err == ""


def test_download_failure_lists_files_and_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_download(monkeypatch, DownloadSummary(downloaded=["a.csv"], failed={"b.csv": "HTTP 404"}))

    assert main(["download"]) == 1
    captured = capsys.readouterr()
    assert "Com erro: 1" in captured.out
    assert "b.csv: HTTP 404" in captured.err


def test_invalid_config_shows_only_the_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = fake_download(monkeypatch, DownloadSummary())
    monkeypatch.setattr(cli, "load_config", lambda: load_config(tmp_path))

    assert main(["download"]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"fontes.toml: arquivo não encontrado em {tmp_path}.\n"
    assert captured.out == ""
    assert calls == []


def test_interruption_ends_with_short_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_download(monkeypatch, KeyboardInterrupt())

    assert main(["download"]) == 1
    assert capsys.readouterr().err == "\nInterrompido.\n"


def test_load_uses_config_and_prints_total(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []

    def fake(files: Any, ufs: Any, raw_dir: Path, db_path: Path) -> LoadSummary:
        calls.append((len(files), ufs, raw_dir, db_path))
        return LoadSummary(files=24, read=1_234_567, loaded=8_900)

    monkeypatch.setattr(cli, "load_files", fake)

    assert main(["load"]) == 0
    assert calls == [(24, ("SP",), cli.RAW_DIR, cli.DB_PATH)]
    captured = capsys.readouterr()
    assert "Arquivos: 24 | Linhas lidas: 1.234.567 | Linhas carregadas: 8.900" in captured.out
    assert captured.err == ""


def test_load_failure_shows_only_the_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake(*args: Any) -> LoadSummary:
        raise LoadError("a.csv: a linha 4 do arquivo está malformada.")

    monkeypatch.setattr(cli, "load_files", fake)

    assert main(["load"]) == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "a.csv: a linha 4 do arquivo está malformada.\n"
        "A carga foi cancelada e nada mudou no banco.\n"
    )
    assert "Linhas" not in captured.out


def test_transform_uses_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []
    monkeypatch.setattr(cli, "run_sql_files", lambda *args: calls.append(args))

    def fake_report(db_path: Path) -> Report:
        calls.append(db_path)
        return Report(files=[("a.csv", 1_234, 0, 0, 0, 1_234)], reasons=[])

    monkeypatch.setattr(cli, "read_report", fake_report)

    assert main(["transform"]) == 0
    assert calls == [(load_config().parameters, cli.SQL_DIR, cli.DB_PATH), cli.DB_PATH]
    captured = capsys.readouterr()
    assert "Transformação concluída." in captured.out
    assert "1.234" in captured.out
    assert captured.err == ""


def test_report_failure_says_the_model_was_saved(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_report(db_path: Path) -> Report:
        raise ReportError("banco: não foi possível ler o resumo.")

    monkeypatch.setattr(cli, "run_sql_files", lambda *args: None)
    monkeypatch.setattr(cli, "read_report", fake_report)

    assert main(["transform"]) == 1
    assert capsys.readouterr().err == (
        "banco: não foi possível ler o resumo.\nO modelo foi gravado; só o resumo falhou.\n"
    )


def test_transform_failure_shows_only_the_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake(*args: Any) -> None:
        raise TransformError("01_a.sql: falha na instrução 2.")

    monkeypatch.setattr(cli, "run_sql_files", fake)

    assert main(["transform"]) == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "01_a.sql: falha na instrução 2.\nA transformação foi cancelada e nada mudou no banco.\n"
    )
    assert captured.out == ""
