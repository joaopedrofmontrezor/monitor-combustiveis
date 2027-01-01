"""Tabelas do schema modelo: municípios, postos, produtos, preços e o relatório de carga."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from itertools import permutations
from pathlib import Path

import duckdb
import pytest
from sql_database import FILE, PARAMETERS, Database, copy_sql_until, insert_line

from monitor.transform import TransformError, run_sql_files

type Change = dict[str, str | None]
type Line = tuple[str, int, Change]

OTHER_FILE = "2026-01_b.csv"
LAST_SQL = "06_modelo_conferencia.sql"
TABLES = ["municipios", "postos", "produtos", "precos", "rejeitados", "cargas"]


@pytest.fixture(scope="module")
def sql_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return copy_sql_until(LAST_SQL, tmp_path_factory.mktemp("sql"))


@pytest.fixture
def db(sql_dir: Path) -> Iterator[Database]:
    with duckdb.connect() as connection:
        yield Database(connection, sql_dir)


def station(number: int, **others: str | None) -> Change:
    return {"cnpj_da_revenda": f"00.000.000/{number:04}-00", **others}


# Um arquivo com todos os destinos: 1 aceita, 1 duplicada, 2 em conflito, 1 inválida, 1 GNV.
MIXED: list[Change] = [
    {},
    {},
    {"produto": "DIESEL", "valor_de_venda": "5,99"},
    {"produto": "DIESEL", "valor_de_venda": "6,09"},
    {"cnpj_da_revenda": None},
    {"produto": "GNV"},
]


# Estrutura
def test_columns_and_types(db: Database) -> None:
    db.run()
    found = {
        table: db.query(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE "
            f"table_schema = 'modelo' AND table_name = '{table}' ORDER BY ordinal_position"
        )
        for table in ("municipios", "postos", "produtos", "precos", "cargas")
    }
    optional = ["logradouro", "numero", "complemento", "bairro", "cep"]
    counts = ["linhas_uf", "fora_do_escopo", "rejeitadas", "duplicadas", "aceitas"]
    assert found == {
        "municipios": [
            ("municipio_id", "INTEGER", "NO"),
            ("uf", "VARCHAR", "NO"),
            ("nome", "VARCHAR", "NO"),
        ],
        "postos": [
            ("cnpj", "VARCHAR", "NO"),
            ("nome", "VARCHAR", "NO"),
            ("bandeira", "VARCHAR", "NO"),
            *((name, "VARCHAR", "YES") for name in optional),
            ("municipio_id", "INTEGER", "NO"),
        ],
        "produtos": [
            ("produto_id", "INTEGER", "NO"),
            ("nome", "VARCHAR", "NO"),
            ("unidade", "VARCHAR", "NO"),
        ],
        "precos": [
            ("cnpj", "VARCHAR", "NO"),
            ("produto_id", "INTEGER", "NO"),
            ("data_coleta", "DATE", "NO"),
            ("semana_inicio", "DATE", "NO"),
            ("bandeira", "VARCHAR", "NO"),
            ("valor_venda", "DECIMAL(6,3)", "NO"),
            ("arquivo_origem", "VARCHAR", "NO"),
        ],
        "cargas": [
            ("arquivo_origem", "VARCHAR", "NO"),
            *((name, "BIGINT", "NO") for name in counts),
        ],
    }


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO modelo.municipios SELECT 9, uf, nome FROM modelo.municipios",
        "INSERT INTO modelo.produtos VALUES (9, 'ETANOL', 'R$/litro')",
        "INSERT INTO modelo.postos SELECT * FROM modelo.postos",
        "INSERT INTO modelo.precos SELECT * FROM modelo.precos",
        "UPDATE modelo.postos SET municipio_id = 99",
        "UPDATE modelo.precos SET produto_id = 99",
        "UPDATE modelo.precos SET cnpj = '99999999999999'",
    ],
)
def test_keys_are_enforced(db: Database, sql: str) -> None:
    db.fill({})
    db.run()
    with pytest.raises(duckdb.ConstraintException):
        db.query(sql)


def test_products_are_fixed(db: Database) -> None:
    db.run()
    assert db.query("SELECT * FROM modelo.produtos ORDER BY produto_id") == [
        (1, "GASOLINA COMUM", "R$/litro"),
        (2, "GASOLINA ADITIVADA", "R$/litro"),
        (3, "ETANOL", "R$/litro"),
        (4, "DIESEL", "R$/litro"),
        (5, "DIESEL S10", "R$/litro"),
    ]


def test_price_keeps_its_fields(db: Database) -> None:
    db.fill({"produto": "GASOLINA", "valor_de_venda": "6,199"})
    db.run()
    assert db.query("SELECT * FROM modelo.precos") == [
        (
            "00000000000101",
            1,
            date(2026, 1, 5),
            date(2026, 1, 4),
            "BRANCA",
            Decimal("6.199"),
            FILE,
        )
    ]


# Municípios
def test_cities_are_numbered_by_state_and_name(db: Database) -> None:
    db.fill(
        station(1, municipio="CIDADE B"),
        station(2, municipio="Cidade  Á"),
        station(3, municipio="CIDADE A"),
        station(4, municipio="CIDADE B", estado_sigla="RJ"),
    )
    db.run()
    assert db.query("SELECT * FROM modelo.municipios ORDER BY municipio_id") == [
        (1, "RJ", "CIDADE B"),
        (2, "SP", "CIDADE A"),
        (3, "SP", "CIDADE B"),
    ]
    assert db.query("SELECT municipio_id FROM modelo.postos ORDER BY cnpj") == [
        (3,),
        (2,),
        (2,),
        (1,),
    ]


# Semana
@pytest.mark.parametrize(
    ("day", "sunday"),
    [
        (date(2026, 12, 12), date(2026, 12, 6)),
        (date(2026, 12, 13), date(2026, 12, 13)),
        (date(2026, 12, 19), date(2026, 12, 13)),
        (date(2026, 12, 20), date(2026, 12, 20)),
        # Virada do ano.
        (date(2025, 12, 31), date(2025, 12, 28)),
        (date(2026, 1, 3), date(2025, 12, 28)),
        (date(2026, 1, 4), date(2026, 1, 4)),
    ],
)
def test_week_goes_from_sunday_to_saturday(db: Database, day: date, sunday: date) -> None:
    db.fill({"data_da_coleta": f"{day:%d/%m/%Y}"}, file=f"{day:%Y-%m}_a.csv")
    db.run()
    assert db.query("SELECT data_coleta, semana_inicio FROM modelo.precos") == [(day, sunday)]


# Postos: a coleta mais recente
def attributes(tag: str) -> Change:
    """Todos os atributos do posto com a mesma marca, para achar colunas misturadas."""
    return {
        "revenda": f"POSTO {tag}",
        "bandeira": f"BANDEIRA {tag}",
        "nome_da_rua": f"RUA {tag}",
        "numero_rua": f"N {tag}",
        "complemento": f"LOJA {tag}",
        "bairro": f"BAIRRO {tag}",
        "cep": f"CEP {tag}",
        "municipio": f"CIDADE {tag}",
    }


# Cada linha vence a anterior por um só critério: data, arquivo e linha. 10 vem depois de 9 porque
# a linha é comparada como número.
BY_RECENCY: list[Line] = [
    ("2026-01_z.csv", 90, {"data_da_coleta": "05/01/2026", **attributes("A")}),
    (FILE, 80, {"data_da_coleta": "06/01/2026", **attributes("B")}),
    (OTHER_FILE, 9, {"data_da_coleta": "06/01/2026", "produto": "DIESEL", **attributes("C")}),
    (OTHER_FILE, 10, {"data_da_coleta": "06/01/2026", "produto": "GASOLINA", **attributes("D")}),
]


@pytest.mark.parametrize(("size", "tag"), [(2, "B"), (3, "C"), (4, "D")])
def test_attributes_come_from_the_latest_line_in_any_order(
    sql_dir: Path, size: int, tag: str
) -> None:
    for order in permutations(BY_RECENCY[:size]):
        with duckdb.connect() as connection:
            db = Database(connection, sql_dir)
            for line in order:
                db.insert(*line)
            db.run()
            assert db.query(
                "SELECT p.* EXCLUDE (cnpj, municipio_id), m.nome FROM modelo.postos AS p "
                "JOIN modelo.municipios AS m USING (municipio_id)"
            ) == [tuple(attributes(tag).values())]


def test_null_attribute_in_the_latest_line_stays_null(db: Database) -> None:
    optional = ["nome_da_rua", "numero_rua", "complemento", "bairro", "cep"]
    db.fill(
        {"data_da_coleta": "05/01/2026", **attributes("A")},
        {"data_da_coleta": "06/01/2026", **attributes("B"), **dict.fromkeys(optional, None)},
    )
    db.run()
    assert db.query(
        "SELECT nome, bandeira, logradouro, numero, complemento, bairro, cep FROM modelo.postos"
    ) == [("POSTO B", "BANDEIRA B", None, None, None, None, None)]


def test_old_prices_keep_the_old_brand(db: Database) -> None:
    db.fill(
        {"data_da_coleta": "05/01/2026", "bandeira": "BANDEIRA X"},
        {"data_da_coleta": "12/01/2026", "bandeira": "BRANCA"},
    )
    db.run()
    assert db.query("SELECT data_coleta, bandeira FROM modelo.precos ORDER BY data_coleta") == [
        (date(2026, 1, 5), "BANDEIRA X"),
        (date(2026, 1, 12), "BRANCA"),
    ]
    assert db.query("SELECT bandeira FROM modelo.postos") == [("BRANCA",)]


def test_only_accepted_lines_reach_the_model(db: Database) -> None:
    newer = {"data_da_coleta": "30/01/2026"}
    db.fill(
        station(1, revenda="POSTO ACEITO"),
        # Duplicada, fora do escopo e rejeitada do mesmo posto não mudam os atributos.
        station(1, revenda="POSTO DUPLICADO"),
        station(1, revenda="POSTO GNV", produto="GNV", **newer),
        station(1, revenda="POSTO REJEITADO", valor_de_venda="72,90", **newer),
        # Postos sem nenhuma linha aceita, em cidades que só eles têm.
        station(2, municipio="CIDADE REJEITADA", valor_de_venda="abc"),
        station(3, municipio="CIDADE GNV", produto="GNV"),
    )
    db.run()
    assert db.query("SELECT cnpj, nome FROM modelo.postos") == [("00000000000100", "POSTO ACEITO")]
    assert db.query("SELECT nome FROM modelo.municipios") == [("CIDADE FICTICIA",)]
    assert db.query("SELECT count(*) FROM modelo.precos") == [(1,)]


# Relatório de carga
def test_report_counts_each_destination_by_file(db: Database) -> None:
    db.fill(*MIXED)
    db.fill({"data_da_coleta": "06/01/2026"}, file=OTHER_FILE)
    db.fill({"produto": "GNV"}, file="2026-01_c.csv")
    db.fill({"cnpj_da_revenda": None}, file="2026-01_d.csv")
    db.run()
    assert db.query("SELECT * FROM modelo.cargas ORDER BY arquivo_origem") == [
        (FILE, 6, 1, 3, 1, 1),
        (OTHER_FILE, 1, 0, 0, 0, 1),
        ("2026-01_c.csv", 1, 1, 0, 0, 0),
        ("2026-01_d.csv", 1, 0, 1, 0, 0),
    ]


def test_no_lines_gives_an_empty_model(db: Database) -> None:
    db.run()
    for table in ("municipios", "postos", "precos", "cargas"):
        assert db.query(f"SELECT count(*) FROM modelo.{table}") == [(0,)]


# Execuções repetidas e falhas, com o banco em arquivo
class Project:
    """Banco em arquivo e uma cópia dos SQLs, para acrescentar etapas que provocam falhas."""

    def __init__(self, root: Path) -> None:
        self.path = root / "teste.duckdb"
        self.sql_dir = copy_sql_until(LAST_SQL, root / "sql")
        with duckdb.connect(self.path) as connection:
            Database(connection, self.sql_dir).fill(*MIXED)

    def add(self, *changes: Change, file: str) -> None:
        with duckdb.connect(self.path) as connection:
            for number, change in enumerate(changes, start=1):
                insert_line(connection, file, number, change)

    def script(self, name: str, sql: str) -> None:
        (self.sql_dir / name).write_text(sql, encoding="utf-8")

    def run(self) -> None:
        run_sql_files(PARAMETERS, self.sql_dir, self.path)

    def tables(self) -> dict[str, list[tuple]]:
        with duckdb.connect(self.path, read_only=True) as connection:
            return {
                name: connection.execute(f"SELECT * FROM modelo.{name} ORDER BY ALL").fetchall()
                for name in TABLES
            }


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def test_running_twice_gives_the_same_result(project: Project) -> None:
    project.add(*(station(n, municipio=f"CIDADE {n % 7}") for n in range(1, 40)), file=OTHER_FILE)
    project.run()
    first = project.tables()
    assert len(first["municipios"]) == 8
    project.run()
    assert project.tables() == first


@pytest.mark.parametrize(
    ("name", "sql", "message"),
    [
        pytest.param(
            "04b_perde_preco.sql",
            f"DELETE FROM modelo.precos WHERE arquivo_origem = '{OTHER_FILE}'",
            f"A conta de modelo.cargas não fecha:\n  {OTHER_FILE}: linhas_uf 2, "
            "fora_do_escopo 1, rejeitadas 0, duplicadas 0, aceitas 0",
            id="linha perdida",
        ),
        pytest.param(
            "05b_muda_preco.sql",
            "DELETE FROM modelo.precos",
            "modelo.cargas tem 2 linhas aceitas, mas modelo.precos tem 0.",
            id="total de precos",
        ),
        pytest.param(
            "05b_tira_arquivo.sql",
            f"DELETE FROM modelo.cargas WHERE arquivo_origem = '{OTHER_FILE}'",
            f"Arquivos fora de modelo.cargas: {OTHER_FILE}",
            id="arquivo fora do relatorio",
        ),
    ],
)
def test_failed_check_keeps_the_previous_model(
    project: Project, name: str, sql: str, message: str
) -> None:
    project.run()
    before = project.tables()
    project.add({"data_da_coleta": "06/01/2026"}, {"produto": "GNV"}, file=OTHER_FILE)
    project.script(name, sql)
    with pytest.raises(TransformError, match=r"^06_modelo_conferencia\.sql: ") as error:
        project.run()
    assert str(error.value).endswith(message)
    assert project.tables() == before


def test_error_in_the_middle_keeps_the_previous_model(project: Project) -> None:
    project.run()
    before = project.tables()
    project.add({"data_da_coleta": "06/01/2026"}, file=OTHER_FILE)
    project.script("04b_falha.sql", "SELECT * FROM nao_existe")
    with pytest.raises(TransformError, match=r"^04b_falha\.sql: "):
        project.run()
    assert project.tables() == before
    # Sem a falha, a mesma carga nova chega ao modelo.
    (project.sql_dir / "04b_falha.sql").unlink()
    project.run()
    assert len(project.tables()["precos"]) == len(before["precos"]) + 1
