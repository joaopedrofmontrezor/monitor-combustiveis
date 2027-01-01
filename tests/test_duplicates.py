"""Regras L11 e L12, em staging.classificadas, e a tabela modelo.rejeitados."""

from collections.abc import Iterator
from itertools import permutations
from pathlib import Path

import duckdb
import pytest
from sql_database import VALID, Database, copy_sql_until

from monitor.load import COLUMNS
from monitor.transform import TransformError

type Change = dict[str, str | None]
type Line = tuple[str, int, Change]

ACCEPTED = (False, None)
DUPLICATE = (True, None)
CONFLICT = (False, "preco_conflitante")


@pytest.fixture(scope="module")
def sql_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return copy_sql_until("03_modelo_rejeitados.sql", tmp_path_factory.mktemp("sql"))


@pytest.fixture
def db(sql_dir: Path) -> Iterator[Database]:
    with duckdb.connect() as connection:
        yield Database(connection, sql_dir)


def price(value: str, **others: str | None) -> Change:
    return {"valor_de_venda": value, **others}


def classify(db: Database, *changes: Change) -> list[tuple]:
    db.fill(*changes)
    db.run()
    return db.query("SELECT duplicada, motivo FROM staging.classificadas ORDER BY linha")


def check_invariants(db: Database) -> None:
    [(cleaned,)] = db.query("SELECT count(*) FROM staging.coletas")
    assert db.query("SELECT count(*) FROM staging.classificadas") == [(cleaned,)]
    # Soma com nulo é nula, por isso esta consulta também pega um estado nulo.
    assert db.query(
        "SELECT count(*) FROM staging.classificadas WHERE (fora_do_escopo::INTEGER "
        "+ duplicada::INTEGER + (motivo IS NOT NULL)::INTEGER <= 1) IS NOT TRUE"
    ) == [(0,)]
    assert db.query(
        "SELECT count(*) FROM (SELECT 1 FROM staging.classificadas "
        "WHERE NOT fora_do_escopo AND NOT duplicada AND motivo IS NULL "
        "GROUP BY cnpj, produto, data_coleta HAVING count(*) > 1)"
    ) == [(0,)]
    keys = "SELECT arquivo_origem, linha, motivo FROM"
    assert db.query(f"{keys} modelo.rejeitados ORDER BY ALL") == db.query(
        f"{keys} staging.classificadas WHERE motivo IS NOT NULL ORDER BY ALL"
    )


# L11
def test_three_equal_lines_keep_the_first(db: Database) -> None:
    assert classify(db, {}, {}, {}) == [ACCEPTED, DUPLICATE, DUPLICATE]
    assert db.query("SELECT count(*) FROM modelo.rejeitados") == [(0,)]


def test_same_value_with_different_text_is_a_duplicate(db: Database) -> None:
    found = classify(db, price("7,2"), price("7,20"), price("7.200"))
    assert found == [ACCEPTED, DUPLICATE, DUPLICATE]


def test_key_is_compared_after_cleaning(db: Database) -> None:
    same = {"cnpj_da_revenda": "00000000000101", "produto": " etanol "}
    assert classify(db, {}, same) == [ACCEPTED, DUPLICATE]


@pytest.mark.parametrize(
    "other",
    [
        pytest.param({"produto": "GASOLINA"}, id="produto"),
        pytest.param({"data_da_coleta": "06/01/2026"}, id="data"),
        pytest.param({"cnpj_da_revenda": "00.000.000/0002-02"}, id="posto"),
    ],
)
@pytest.mark.parametrize("value", ["4,22", "4,99"])
def test_different_key_is_not_a_repetition(db: Database, other: Change, value: str) -> None:
    assert classify(db, price("4,22"), price(value, **other)) == [ACCEPTED, ACCEPTED]


# L12
def test_conflict_rejects_the_whole_group(db: Database) -> None:
    found = classify(db, price("5,99"), price("5,99"), price("6,09"))
    assert found == [CONFLICT, CONFLICT, CONFLICT]
    assert db.query("SELECT valor_de_venda, motivo FROM modelo.rejeitados ORDER BY linha") == [
        ("5,99", "preco_conflitante"),
        ("5,99", "preco_conflitante"),
        ("6,09", "preco_conflitante"),
    ]


def test_smallest_difference_is_a_conflict(db: Database) -> None:
    assert classify(db, price("5,99"), price("5,991")) == [CONFLICT, CONFLICT]


# Entre arquivos e em qualquer ordem de leitura
def results_in_every_order(lines: list[Line], columns: str, sql_dir: Path) -> list[tuple]:
    """Classifica as linhas em todas as ordens de gravação e exige um só resultado."""
    results = []
    for order in permutations(lines):
        with duckdb.connect() as connection:
            db = Database(connection, sql_dir)
            for line in order:
                db.insert(*line)
            db.run()
            check_invariants(db)
            results.append(
                db.query(
                    f"SELECT {columns} FROM staging.classificadas ORDER BY arquivo_origem, linha"
                )
            )
    assert all(result == results[0] for result in results)
    return results[0]


def test_first_file_and_then_first_line_wins_in_any_order(sql_dir: Path) -> None:
    # Mesmo preço, bandeiras diferentes. 9 vem antes de 10: a linha é comparada como número.
    lines: list[Line] = [
        ("2026-01_b.csv", 1, {"bandeira": "BANDEIRA X"}),
        ("2026-01_a.csv", 10, {"bandeira": "BANDEIRA Y"}),
        ("2026-01_a.csv", 9, {"bandeira": "BRANCA"}),
    ]
    columns = "arquivo_origem, linha, bandeira, duplicada, motivo"
    assert results_in_every_order(lines, columns, sql_dir) == [
        ("2026-01_a.csv", 9, "BRANCA", False, None),
        ("2026-01_a.csv", 10, "BANDEIRA Y", True, None),
        ("2026-01_b.csv", 1, "BANDEIRA X", True, None),
    ]


def test_conflict_between_files_in_any_order(sql_dir: Path) -> None:
    lines: list[Line] = [
        ("2026-01_a.csv", 1, price("5,99")),
        ("2026-01_b.csv", 1, price("5,99")),
        ("2026-01_c.csv", 1, price("6,09")),
    ]
    assert results_in_every_order(lines, "duplicada, motivo", sql_dir) == [CONFLICT] * 3


# Linha que não é válida fica fora do agrupamento
@pytest.mark.parametrize(
    ("invalid", "reason"),
    [
        pytest.param(price("4,22", cnpj_da_revenda=None), "cnpj_invalido", id="cnpj, igual"),
        pytest.param(price("9,99", cnpj_da_revenda=None), "cnpj_invalido", id="cnpj, diferente"),
        pytest.param(price("72,90"), "valor_implausivel", id="faixa"),
        pytest.param(price("abc"), "valor_invalido", id="valor nulo"),
        pytest.param(price("4,22", unidade_de_medida="litro"), "unidade_invalida", id="unidade"),
        pytest.param(price("9,99", unidade_de_medida="litro"), "unidade_invalida", id="unidade 2"),
        pytest.param(price("4,22", produto="GNV"), None, id="fora do escopo, igual"),
        pytest.param(price("9,99", produto="GNV"), None, id="fora do escopo, diferente"),
    ],
)
def test_line_that_is_not_valid_does_not_affect_a_valid_one(
    db: Database, invalid: Change, reason: str | None
) -> None:
    # Repetida e antes da válida: não pode virar duplicada nem tirar o lugar dela.
    found = classify(db, invalid, invalid, price("4,22"))
    assert found == [(False, reason), (False, reason), ACCEPTED]
    check_invariants(db)


def test_out_of_scope_lines_with_different_prices_have_no_reason(db: Database) -> None:
    found = classify(db, price("4,22", produto="GNV"), price("4,99", produto="GNV"))
    assert found == [(False, None), (False, None)]


# modelo.rejeitados
def test_rejected_keeps_the_original_text(db: Database) -> None:
    change = price(" 72,90 ", municipio="São  Fictício", complemento="", produto=" etanol")
    classify(db, {}, change)
    assert db.query("SELECT * FROM modelo.rejeitados") == [
        (*(VALID | change).values(), "2026-01_a.csv", 2, "valor_implausivel")
    ]


def test_new_tables_columns(db: Database) -> None:
    classify(db, {})

    def columns(schema: str, table: str) -> list[tuple]:
        return db.query(
            "SELECT column_name, data_type FROM information_schema.columns "
            f"WHERE table_schema = '{schema}' AND table_name = '{table}' ORDER BY ordinal_position"
        )

    *cleaned, reason = columns("staging", "coletas")
    assert columns("staging", "classificadas") == [*cleaned, ("duplicada", "BOOLEAN"), reason]
    assert columns("modelo", "rejeitados") == [
        *((name, "VARCHAR") for name in COLUMNS.values()),
        ("arquivo_origem", "VARCHAR"),
        ("linha", "BIGINT"),
        ("motivo", "VARCHAR"),
    ]


def test_repeated_origin_is_an_error(db: Database) -> None:
    db.insert("2026-01_a.csv", 1, price("abc"))
    db.insert("2026-01_a.csv", 1, price("abc"))
    with pytest.raises(TransformError, match=r"^02_staging_classificadas\.sql: .*Constraint"):
        db.run()


# Conjunto
MIXED: list[Change] = [
    {},
    {},
    price("5,99", produto="DIESEL"),
    price("5,99", produto="DIESEL"),
    price("6,09", produto="DIESEL"),
    price("4,44", produto="GNV"),
    price("4,55", produto="GNV"),
    price("4,22", cnpj_da_revenda=None),
    price("4,33", cnpj_da_revenda=None),
    price("72,90"),
    price("4,22", data_da_coleta="06/01/2026"),
    dict.fromkeys(VALID, None),
]


def test_every_line_has_exactly_one_state(db: Database) -> None:
    db.fill(*MIXED)
    db.fill(*MIXED, file="2026-01_b.csv")
    db.run()
    check_invariants(db)
    assert db.query(
        "SELECT count(*), count_if(fora_do_escopo), count_if(duplicada), count(motivo), "
        "count_if(NOT fora_do_escopo AND NOT duplicada AND motivo IS NULL) "
        "FROM staging.classificadas"
    ) == [(24, 4, 4, 14, 2)]


def test_running_twice_gives_the_same_result(db: Database) -> None:
    def tables() -> list[list[tuple]]:
        return [
            db.query(f"SELECT * FROM {table} ORDER BY arquivo_origem, linha")
            for table in ("staging.classificadas", "modelo.rejeitados")
        ]

    db.fill(*MIXED)
    db.run()
    first = tables()
    db.run()
    assert tables() == first
    assert [len(rows) for rows in first] == [12, 7]
