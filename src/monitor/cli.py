"""Linha de comando do projeto."""

import argparse
import io
import sys
from collections.abc import Sequence
from typing import NoReturn

from monitor.config import ConfigError, load_config
from monitor.database import DB_PATH
from monitor.download import RAW_DIR, download_files
from monitor.load import LoadError, format_count, load_files
from monitor.report import ReportError, format_report, read_report
from monitor.transform import SQL_DIR, TransformError, run_sql_files

EXIT_FAILURE = 1
EXIT_USAGE = 2

COMMANDS = {
    "download": "baixa os CSVs da ANP para data/raw/",
    "load": "carrega os CSVs no banco, na camada raw",
    "transform": "roda os SQLs: limpeza, modelo e análises",
    "export": "grava os Parquets em data/export/",
    "run": "roda as quatro etapas em sequência",
}


class PortugueseParser(argparse.ArgumentParser):
    """ArgumentParser com ajuda e erros em português."""

    def __init__(self, **kwargs) -> None:
        super().__init__(add_help=False, **kwargs)

    def add_help_option(self) -> None:
        options = self.add_argument_group("opções")
        options.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")

    def format_usage(self) -> str:
        return _translate_usage(super().format_usage())

    def format_help(self) -> str:
        return _translate_usage(super().format_help())

    def error(self, message: str) -> NoReturn:
        # A mensagem do argparse vem em inglês, por isso não é repassada.
        self.print_usage(sys.stderr)
        self.exit(
            EXIT_USAGE,
            f"{self.prog}: erro: comando ou opção inválida. Veja a ajuda com --help.\n",
        )


def _translate_usage(text: str) -> str:
    prefix = "usage: "
    return f"uso: {text.removeprefix(prefix)}" if text.startswith(prefix) else text


def build_parser() -> PortugueseParser:
    parser = PortugueseParser(
        prog="monitor",
        description="Preços de combustíveis da ANP: do download aos arquivos do painel.",
    )
    subparsers = parser.add_subparsers(dest="command", title="comandos", metavar="<comando>")
    for name, summary in COMMANDS.items():
        command = subparsers.add_parser(name, help=summary, description=summary)
        command.add_help_option()
        if name == "download":
            command.add_argument(
                "--force", action="store_true", help="baixa de novo o que já existe"
            )
    parser.add_help_option()
    return parser


def _use_utf8_output() -> None:
    # Fora do console, o Python no Windows usa a codificação do sistema e quebra os acentos.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")


def _run_download(force: bool) -> int:
    files = load_config().sources.files
    summary = download_files(files, RAW_DIR, force=force)
    print(
        f"\nBaixados: {len(summary.downloaded)} | Pulados: {len(summary.skipped)}"
        f" | Com erro: {len(summary.failed)}",
        flush=True,
    )
    if not summary.failed:
        return 0
    print("Não foram baixados:", file=sys.stderr)
    for filename, message in summary.failed.items():
        print(f"  {filename}: {message}", file=sys.stderr)
    return EXIT_FAILURE


def _run_load() -> int:
    sources = load_config().sources
    try:
        summary = load_files(sources.files, sources.ufs, RAW_DIR, DB_PATH)
    except LoadError as error:
        # O progresso pode ter parado no meio de uma linha.
        print(flush=True)
        print(f"{error}\nA carga foi cancelada e nada mudou no banco.", file=sys.stderr)
        return EXIT_FAILURE
    print(
        f"\nArquivos: {summary.files} | Linhas lidas: {format_count(summary.read)}"
        f" | Linhas carregadas: {format_count(summary.loaded)}"
    )
    return 0


def _run_transform() -> int:
    parameters = load_config().parameters
    try:
        run_sql_files(parameters, SQL_DIR, DB_PATH)
    except TransformError as error:
        # O progresso já mostrado precisa sair antes do erro.
        sys.stdout.flush()
        print(f"{error}\nA transformação foi cancelada e nada mudou no banco.", file=sys.stderr)
        return EXIT_FAILURE
    print("\nTransformação concluída.\n", flush=True)
    try:
        report = read_report(DB_PATH)
    except ReportError as error:
        print(f"{error}\nO modelo foi gravado; só o resumo falhou.", file=sys.stderr)
        return EXIT_FAILURE
    print(format_report(report))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _use_utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return EXIT_USAGE
    try:
        if args.command == "download":
            return _run_download(args.force)
        if args.command == "load":
            return _run_load()
        if args.command == "transform":
            return _run_transform()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_FAILURE
    except KeyboardInterrupt:
        print("\nInterrompido.", file=sys.stderr)
        return EXIT_FAILURE
    print(f"O comando '{args.command}' ainda não foi implementado.", file=sys.stderr)
    return EXIT_FAILURE
