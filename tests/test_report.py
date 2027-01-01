from pathlib import Path

import duckdb
import pytest
from sql_database import FILE, Database, copy_sql_until

from monitor.report import Report, ReportError, format_report, read_report


def test_report_is_read_from_the_model(tmp_path: Path) -> None:
    path = tmp_path / "teste.duckdb"
    sql_dir = copy_sql_until("06_modelo_conferencia.sql", tmp_path / "sql")
    with duckdb.connect(path) as connection:
        db = Database(connection, sql_dir)
        db.fill({}, {"valor_de_venda": "abc"}, {"valor_de_venda": "0"}, {"cnpj_da_revenda": None})
        db.fill({"produto": "GNV"}, file="2026-01_b.csv")
        db.run()
    assert read_report(path) == Report(
        files=[(FILE, 4, 0, 3, 0, 1), ("2026-01_b.csv", 1, 1, 0, 0, 0)],
        reasons=[("valor_invalido", 2), ("cnpj_invalido", 1)],
    )


def test_report_shows_files_total_and_reasons() -> None:
    report = Report(
        files=[("a.csv", 1_500, 100, 12, 0, 1_388), ("b.csv", 10, 0, 1, 2, 7)],
        reasons=[("valor_invalido", 12), ("cnpj_invalido", 1)],
    )
    assert format_report(report).splitlines() == [
        "Arquivo  Linhas UF  Fora do escopo  Rejeitadas  Duplicadas  Aceitas",
        "a.csv        1.500             100          12           0    1.388",
        "b.csv           10               0           1           2        7",
        "Total        1.510             100          13           2    1.395",
        "",
        "Rejeitadas por motivo:",
        "  valor_invalido  12",
        "  cnpj_invalido    1",
    ]


def test_empty_report() -> None:
    assert format_report(Report(files=[], reasons=[])).splitlines() == [
        "Arquivo  Linhas UF  Fora do escopo  Rejeitadas  Duplicadas  Aceitas",
        "Total            0               0           0           0        0",
        "",
        "Rejeitadas por motivo: nenhuma",
    ]


def test_missing_model_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "teste.duckdb"
    duckdb.connect(path).close()
    with pytest.raises(ReportError, match=r"^teste\.duckdb: não foi possível ler o resumo"):
        read_report(path)
