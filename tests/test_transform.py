from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from monitor.config import Parameters
from monitor.transform import TransformError, run_sql_files, sql_parameters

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


class Database:
    """Banco e pasta de SQLs temporários."""

    def __init__(self, root: Path) -> None:
        self.path = root / "teste.duckdb"
        self.sql_dir = root / "sql"
        self.sql_dir.mkdir()

    def create(self) -> None:
        with duckdb.connect(self.path) as connection:
            connection.execute("CREATE SCHEMA raw; CREATE TABLE raw.coletas (linha BIGINT)")

    def script(self, name: str, sql: str) -> None:
        (self.sql_dir / name).write_text(sql, encoding="utf-8")

    def run(self) -> None:
        run_sql_files(PARAMETERS, self.sql_dir, self.path)

    def query(self, sql: str) -> list[tuple]:
        with duckdb.connect(self.path, read_only=True) as connection:
            return connection.execute(sql).fetchall()


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return Database(tmp_path)


def test_files_run_in_name_order(db: Database, capsys: pytest.CaptureFixture[str]) -> None:
    db.create()
    db.script("10_c.sql", "INSERT INTO ordem VALUES ('c')")
    db.script("02_b.sql", "INSERT INTO ordem VALUES ('b');")
    db.script("01_a.sql", "CREATE TABLE ordem (nome VARCHAR); INSERT INTO ordem VALUES ('a');")
    db.script("00_nota.txt", "isto não é SQL")
    db.run()
    assert db.query("SELECT nome FROM ordem ORDER BY rowid") == [("a",), ("b",), ("c",)]
    assert capsys.readouterr().out == "[1/3] 01_a.sql\n[2/3] 02_b.sql\n[3/3] 10_c.sql\n"


def test_each_statement_receives_only_its_parameters(db: Database) -> None:
    db.create()
    db.script(
        "01_a.sql",
        """
        -- Um $comentario e um '$texto' não são parâmetros.
        CREATE TABLE sem AS SELECT '$texto' AS valor;
        CREATE TABLE um AS SELECT $limpeza_valor_minimo AS a, $limpeza_valor_minimo AS b;
        CREATE TABLE dois AS SELECT $ranking_minimo_postos AS a, $etanol_minimo_postos AS b;
        """,
    )
    db.run()
    assert db.query("SELECT * FROM sem") == [("$texto",)]
    assert db.query("SELECT * FROM um") == [(Decimal("1.00"), Decimal("1.00"))]
    assert db.query("SELECT * FROM dois") == [(3, 4)]


def test_parameter_names_are_section_and_key() -> None:
    assert sql_parameters(PARAMETERS) == {
        "limpeza_valor_minimo": Decimal("1.00"),
        "limpeza_valor_maximo": Decimal("20.00"),
        "ranking_minimo_postos": 3,
        "etanol_minimo_postos": 4,
        "etanol_limite_compensa": Decimal("0.70"),
        "etanol_limite_depende": Decimal("0.75"),
        "postos_minimo_postos": 5,
        "postos_diferenca_muito_acima": Decimal("0.05"),
    }


@pytest.mark.parametrize(
    ("sql", "problem"),
    [
        (
            "SELECT 1; SELECT $limite_errado",
            r"a instrução 2 usa parâmetro que não existe: \$limite_errado\.$",
        ),
        ("SELECT 1; SELECT * FROM nao_existe;", r"falha na instrução 2 \(CatalogException\)"),
        ("SELECT 1; SELEC 2;", r"SQL malformado \(ParserException\)"),
    ],
)
def test_error_cites_the_file_and_undoes_everything(db: Database, sql: str, problem: str) -> None:
    db.create()
    db.script("01_a.sql", "CREATE TABLE antes AS SELECT 1 AS a")
    db.script("02_b.sql", sql)
    with pytest.raises(TransformError, match=rf"^02_b\.sql: {problem}"):
        db.run()
    assert db.query(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'antes'"
    ) == [(0,)]


def test_missing_database_is_not_created(db: Database) -> None:
    with pytest.raises(TransformError, match="ainda não existe.\nCarregue os dados com: uv run"):
        db.run()
    assert not db.path.exists()


def test_missing_raw_table_asks_for_load(db: Database) -> None:
    duckdb.connect(db.path).close()
    with pytest.raises(TransformError, match="raw.coletas não existe.\nCarregue .* monitor load"):
        db.run()


def test_folder_without_sql_is_an_error(db: Database) -> None:
    db.create()
    with pytest.raises(TransformError, match=r"^Nenhum arquivo \.sql encontrado"):
        db.run()


def test_file_that_is_not_utf8_is_an_error(db: Database) -> None:
    db.create()
    (db.sql_dir / "01_a.sql").write_bytes("SELECT 'ação'".encode("latin-1"))
    with pytest.raises(TransformError, match=r"^01_a\.sql: não foi possível ler o arquivo"):
        db.run()
