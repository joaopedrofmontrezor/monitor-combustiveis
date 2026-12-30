"""Banco em memória para testar os SQLs do projeto, com linhas fictícias."""

from decimal import Decimal
from pathlib import Path

import duckdb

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


class Database:
    """Banco em memória com linhas fictícias em raw.coletas."""

    def __init__(self, connection: duckdb.DuckDBPyConnection, sql_dir: Path = SQL_DIR) -> None:
        self.connection = connection
        self.sql_dir = sql_dir
        names = ", ".join(f"{name} VARCHAR" for name in COLUMNS.values())
        connection.execute("CREATE SCHEMA raw")
        connection.execute(
            f"CREATE TABLE raw.coletas ({names}, arquivo_origem VARCHAR, linha BIGINT)"
        )

    def fill(self, *changes: dict[str, str | None], file: str = "a.csv") -> None:
        for number, change in enumerate(changes, start=1):
            self.insert(file, number, change)

    def insert(self, file: str, line: int, change: dict[str, str | None]) -> None:
        assert change.keys() <= VALID.keys()
        values = [*(VALID | change).values(), file, line]
        marks = ", ".join("?" * len(values))
        self.connection.execute(f"INSERT INTO raw.coletas VALUES ({marks})", values)

    def run(self, parameters: Parameters = PARAMETERS) -> None:
        run_scripts(self.connection, parameters, self.sql_dir)

    def query(self, sql: str) -> list[tuple]:
        return self.connection.execute(sql).fetchall()

    def clean(self, columns: str, *changes: dict[str, str | None]) -> list[tuple]:
        """Limpa as linhas com os SQLs do projeto e devolve as colunas pedidas."""
        self.fill(*changes)
        self.run()
        return self.query(f"SELECT {columns} FROM staging.coletas ORDER BY linha")
