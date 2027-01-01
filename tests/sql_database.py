"""Banco em memória para testar os SQLs do projeto, com linhas fictícias."""

import shutil
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from monitor.config import Parameters
from monitor.load import COLUMNS
from monitor.transform import SQL_DIR, run_scripts

PARAMETERS = Parameters(
    min_plausible_price=Decimal("1.00"),
    max_plausible_price=Decimal("20.00"),
    ranking_min_stations=3,
    ethanol_min_stations=4,
    ethanol_worth_limit=Decimal("0.70"),
    ethanol_depends_limit=Decimal("0.75"),
    city_min_stations=5,
    far_above_ratio=Decimal("0.05"),
)

VALID = {
    "regiao_sigla": "SE",
    "estado_sigla": "SP",
    "municipio": "CIDADE FICTICIA",
    "revenda": "POSTO FICTICIO LTDA",
    "cnpj_da_revenda": " 00.000.000/0001-01",
    "nome_da_rua": "RUA INVENTADA",
    "numero_rua": "1",
    "complemento": None,
    "bairro": "BAIRRO TESTE",
    "cep": "00000-001",
    "produto": "ETANOL",
    "data_da_coleta": "05/01/2026",
    "valor_de_venda": "4,22",
    "valor_de_compra": None,
    "unidade_de_medida": "R$ / litro",
    "bandeira": "BRANCA",
}


# O nome começa com o mês das datas, como nos arquivos da ANP.
FILE = "2026-01_a.csv"


def insert_line(
    connection: duckdb.DuckDBPyConnection, file: str, line: int, change: dict[str, str | None]
) -> None:
    assert change.keys() <= VALID.keys()
    values = [*(VALID | change).values(), file, line]
    marks = ", ".join("?" * len(values))
    connection.execute(f"INSERT INTO raw.coletas VALUES ({marks})", values)


def copy_sql_until(last: str, target: Path, source: Path = SQL_DIR) -> Path:
    """Copia para `target` os SQLs até `last`, o último de que os testes precisam.

    Assim, um SQL novo não deixa mais lentos os testes das etapas anteriores.
    """
    names = sorted(path.name for path in source.glob("*.sql"))
    if last not in names:
        pytest.fail(
            f"{last} não existe em {source.name}/. Corrija o último SQL pedido por este teste. "
            f"Arquivos: {', '.join(names) or 'nenhum'}.",
            pytrace=False,
        )
    target.mkdir(exist_ok=True)
    for name in names[: names.index(last) + 1]:
        shutil.copy(source / name, target)
    return target


class Database:
    """Banco em memória com linhas fictícias em raw.coletas."""

    def __init__(self, connection: duckdb.DuckDBPyConnection, sql_dir: Path) -> None:
        self.connection = connection
        self.sql_dir = sql_dir
        names = ", ".join(f"{name} VARCHAR" for name in COLUMNS.values())
        connection.execute("CREATE SCHEMA raw")
        connection.execute(
            f"CREATE TABLE raw.coletas ({names}, arquivo_origem VARCHAR, linha BIGINT)"
        )

    def fill(self, *changes: dict[str, str | None], file: str = FILE) -> None:
        for number, change in enumerate(changes, start=1):
            self.insert(file, number, change)

    def insert(self, file: str, line: int, change: dict[str, str | None]) -> None:
        insert_line(self.connection, file, line, change)

    def run(self, parameters: Parameters = PARAMETERS) -> None:
        run_scripts(self.connection, parameters, self.sql_dir)

    def query(self, sql: str) -> list[tuple]:
        return self.connection.execute(sql).fetchall()

    def clean(self, columns: str, *changes: dict[str, str | None], file: str = FILE) -> list[tuple]:
        """Limpa as linhas com os SQLs do projeto e devolve as colunas pedidas."""
        self.fill(*changes, file=file)
        self.run()
        return self.query(f"SELECT {columns} FROM staging.coletas ORDER BY linha")
