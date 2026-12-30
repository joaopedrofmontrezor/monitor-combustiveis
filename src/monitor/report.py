"""Resumo da carga mostrado no terminal, lido do modelo já gravado."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb

from monitor.load import format_count

_FILES = """
SELECT arquivo_origem, linhas_uf, fora_do_escopo, rejeitadas, duplicadas, aceitas
FROM modelo.cargas ORDER BY arquivo_origem
"""

_REASONS = """
SELECT motivo, count(*) AS total FROM modelo.rejeitados GROUP BY motivo ORDER BY total DESC, motivo
"""

_HEADER = ("Arquivo", "Linhas UF", "Fora do escopo", "Rejeitadas", "Duplicadas", "Aceitas")


class ReportError(Exception):
    """Falha ao ler o resumo. O modelo já está gravado."""


@dataclass(frozen=True)
class Report:
    # Nome do arquivo e as contagens, na ordem de modelo.cargas.
    files: Sequence[tuple[str, int, int, int, int, int]]
    reasons: Sequence[tuple[str, int]]


def read_report(db_path: Path) -> Report:
    try:
        with duckdb.connect(db_path, read_only=True) as connection:
            return Report(
                files=connection.execute(_FILES).fetchall(),
                reasons=connection.execute(_REASONS).fetchall(),
            )
    except duckdb.Error as error:
        raise ReportError(
            f"{db_path.name}: não foi possível ler o resumo ({type(error).__name__})."
        ) from error


def format_report(report: Report) -> str:
    totals = [sum(column) for column in zip(*(counts for _, *counts in report.files), strict=True)]
    rows = [(name, *map(format_count, counts)) for name, *counts in report.files]
    rows.append(("Total", *map(format_count, totals or [0] * (len(_HEADER) - 1))))
    lines = [*_table([_HEADER, *rows]), ""]
    if report.reasons:
        lines.append("Rejeitadas por motivo:")
        reasons = [(reason, format_count(count)) for reason, count in report.reasons]
        lines += [f"  {line}" for line in _table(reasons)]
    else:
        lines.append("Rejeitadas por motivo: nenhuma")
    return "\n".join(lines)


def _table(rows: Sequence[Sequence[str]]) -> list[str]:
    """Primeira coluna à esquerda, as outras à direita."""
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    return [
        "  ".join(
            [first.ljust(widths[0])]
            + [cell.rjust(width) for cell, width in zip(others, widths[1:], strict=True)]
        )
        for first, *others in rows
    ]
