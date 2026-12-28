import pytest

from monitor.cli import main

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


@pytest.mark.parametrize("command", COMMANDS)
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
