"""Todos os SQLs de `sql/`, de ponta a ponta, e a escolha dos SQLs usada nos outros testes."""

from pathlib import Path

import duckdb
import pytest
from sql_database import PARAMETERS, Database, copy_sql_until

from monitor.transform import SQL_DIR, run_sql_files


def fill_every_destination(db: Database) -> None:
    """Dois estados, duas cidades em cada um, cinco postos por cidade e três semanas."""
    lines: list[dict[str, str | None]] = []
    for station in range(20):
        for day in ("05", "12", "19"):
            for product, price in (("ETANOL", 400), ("GASOLINA", 600)):
                lines.append(
                    {
                        "estado_sigla": ("SP", "RJ")[station % 2],
                        "municipio": f"CIDADE {station % 4}",
                        "cnpj_da_revenda": f"00.000.000/{station:04}-00",
                        "produto": product,
                        "data_da_coleta": f"{day}/01/2026",
                        "valor_de_venda": f"{(price + station + int(day)) / 100:.2f}".replace(
                            ".", ","
                        ),
                    }
                )
    db.fill(
        *lines,
        lines[0],
        {"produto": "DIESEL", "valor_de_venda": "5,99"},
        {"produto": "DIESEL", "valor_de_venda": "6,09"},
        {"cnpj_da_revenda": None},
        {"produto": "GNV"},
    )


def read_tables(path: Path) -> dict[str, list[tuple]]:
    """Todas as tabelas criadas pelos SQLs, sem lista escrita à mão."""
    with duckdb.connect(path, read_only=True) as connection:
        names = connection.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.tables "
            "WHERE table_schema <> 'raw' ORDER BY ALL"
        ).fetchall()
        return {
            name: connection.execute(f"SELECT * FROM {name} ORDER BY ALL").fetchall()
            for (name,) in names
        }


def test_all_sql_files_run_twice_with_the_same_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Como no comando transform: banco em arquivo, conexão própria e a pasta sql/ inteira.
    path = tmp_path / "teste.duckdb"
    with duckdb.connect(path) as connection:
        db = Database(connection, SQL_DIR)
        # Em arquivo, gravar cada linha na própria transação é bem mais lento.
        connection.execute("BEGIN")
        fill_every_destination(db)
        connection.execute("COMMIT")

    run_sql_files(PARAMETERS, SQL_DIR, path)
    names = sorted(file.name for file in SQL_DIR.glob("*.sql"))
    assert [line.split()[1] for line in capsys.readouterr().out.splitlines()] == names

    first = read_tables(path)
    assert {name.split(".")[0] for name in first} == {"staging", "modelo", "analise"}
    # Tabela vazia passaria na comparação sem provar nada. Se a tabela nova precisar de outro
    # tipo de linha, acrescente em fill_every_destination.
    assert [name for name, rows in first.items() if not rows] == []

    run_sql_files(PARAMETERS, SQL_DIR, path)
    assert read_tables(path) == first


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "origem"
    folder.mkdir()
    for name in ("10_c.sql", "02_b.sql", "01_a.sql", "00_nota.txt"):
        (folder / name).write_text("SELECT 1", encoding="utf-8")
    return folder


@pytest.mark.parametrize(
    ("last", "copied"),
    [
        ("01_a.sql", ["01_a.sql"]),
        ("02_b.sql", ["01_a.sql", "02_b.sql"]),
        ("10_c.sql", ["01_a.sql", "02_b.sql", "10_c.sql"]),
    ],
)
def test_copy_stops_at_the_last_sql(
    source: Path, tmp_path: Path, last: str, copied: list[str]
) -> None:
    target = copy_sql_until(last, tmp_path / "sql", source)
    assert sorted(path.name for path in target.iterdir()) == copied


@pytest.mark.parametrize("last", ["03_d.sql", "02", "00_nota.txt"])
def test_unknown_last_sql_fails_with_a_clear_message(
    source: Path, tmp_path: Path, last: str
) -> None:
    with pytest.raises(pytest.fail.Exception) as error:
        copy_sql_until(last, tmp_path / "sql", source)
    assert str(error.value) == (
        f"{last} não existe em origem/. Corrija o último SQL pedido por este teste. "
        "Arquivos: 01_a.sql, 02_b.sql, 10_c.sql."
    )
    assert not (tmp_path / "sql").exists()
