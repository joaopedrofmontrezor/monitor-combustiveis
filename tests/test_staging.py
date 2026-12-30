from collections.abc import Iterator
from datetime import date
from decimal import Decimal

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
NBSP = "\u00a0"
EMPTY = [None, "", "   ", f"\t{NBSP} "]


class Database:
    """Banco em memória com linhas fictícias em raw.coletas."""

    def __init__(self, connection: duckdb.DuckDBPyConnection) -> None:
        self.connection = connection
        names = ", ".join(f"{name} VARCHAR" for name in COLUMNS.values())
        connection.execute("CREATE SCHEMA raw")
        connection.execute(
            f"CREATE TABLE raw.coletas ({names}, arquivo_origem VARCHAR, linha BIGINT)"
        )

    def fill(self, *changes: dict[str, str | None]) -> None:
        for number, change in enumerate(changes, start=1):
            assert change.keys() <= VALID.keys()
            values = [*(VALID | change).values(), "a.csv", number]
            marks = ", ".join("?" * len(values))
            self.connection.execute(f"INSERT INTO raw.coletas VALUES ({marks})", values)

    def run(self, parameters: Parameters = PARAMETERS) -> None:
        run_scripts(self.connection, parameters, SQL_DIR)

    def query(self, sql: str) -> list[tuple]:
        return self.connection.execute(sql).fetchall()

    def clean(self, columns: str, *changes: dict[str, str | None]) -> list[tuple]:
        """Limpa as linhas com os SQLs do projeto e devolve as colunas pedidas."""
        self.fill(*changes)
        self.run()
        return self.query(f"SELECT {columns} FROM staging.coletas ORDER BY linha")


@pytest.fixture
def db() -> Iterator[Database]:
    with duckdb.connect() as connection:
        yield Database(connection)


def test_valid_line_gets_types_and_no_reason(db: Database) -> None:
    assert db.clean("*", {}) == [
        (
            "SP",
            "CIDADE FICTICIA",
            "00000000000101",
            "POSTO FICTICIO LTDA",
            "RUA INVENTADA",
            "1",
            None,
            "BAIRRO TESTE",
            "00000-001",
            "ETANOL",
            "R$ / LITRO",
            "BRANCA",
            date(2026, 1, 5),
            Decimal("4.220"),
            False,
            "a.csv",
            1,
            None,
        )
    ]


def test_staging_columns_and_types(db: Database) -> None:
    db.clean("*", {})
    columns = db.query(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'staging' ORDER BY ordinal_position"
    )
    text = (
        "uf municipio cnpj nome logradouro numero complemento bairro cep produto unidade bandeira"
    )
    assert columns == [
        *((name, "VARCHAR") for name in text.split()),
        ("data_coleta", "DATE"),
        ("valor_venda", "DECIMAL(18,3)"),
        ("fora_do_escopo", "BOOLEAN"),
        ("arquivo_origem", "VARCHAR"),
        ("linha", "BIGINT"),
        ("motivo", "VARCHAR"),
    ]


# L1
@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("  Posto   do  João ", "POSTO DO JOÃO"),
        (f"\t{NBSP}posto{NBSP}\t{NBSP}abc{NBSP}\t", "POSTO ABC"),
        ("POSTO ABC", "POSTO ABC"),
    ],
)
def test_text_is_trimmed_collapsed_and_uppercased(db: Database, raw: str, cleaned: str) -> None:
    columns = {
        "revenda": "nome",
        "nome_da_rua": "logradouro",
        "numero_rua": "numero",
        "complemento": "complemento",
        "bairro": "bairro",
        "cep": "cep",
        "bandeira": "bandeira",
    }
    found = db.clean(", ".join(columns.values()), dict.fromkeys(columns, raw))
    assert found == [(cleaned,) * len(columns)]


@pytest.mark.parametrize("empty", EMPTY)
def test_empty_optional_text_becomes_null(db: Database, empty: str | None) -> None:
    optional = ["nome_da_rua", "numero_rua", "complemento", "bairro", "cep"]
    found = db.clean(
        "logradouro, numero, complemento, bairro, cep, motivo", dict.fromkeys(optional, empty)
    )
    assert found == [(None,) * 6]


def test_spaces_around_typed_fields_are_ignored(db: Database) -> None:
    change = {
        "cnpj_da_revenda": f"{NBSP}00.000.000/0001-01\t",
        "data_da_coleta": f"\t05/01/2026{NBSP}",
        "valor_de_venda": f"{NBSP}4,22\t",
        "produto": f"\tetanol{NBSP}",
    }
    assert db.clean("cnpj, data_coleta, valor_venda, produto, motivo", change) == [
        ("00000000000101", date(2026, 1, 5), Decimal("4.22"), "ETANOL", None)
    ]


# L2
def test_city_spellings_become_the_same(db: Database) -> None:
    spellings = ["SÃO PAULO", "SAO  PAULO", "sa\u0303o paulo", f" São{NBSP}Paulo\t"]
    found = db.clean("municipio, motivo", *({"municipio": city} for city in spellings))
    assert found == [("SAO PAULO", None)] * 4


# L3
@pytest.mark.parametrize(
    ("product", "cleaned"),
    [
        ("GASOLINA", "GASOLINA COMUM"),
        (" gasolina ", "GASOLINA COMUM"),
        ("GASOLINA COMUM", "GASOLINA COMUM"),
        ("GASOLINA  ADITIVADA", "GASOLINA ADITIVADA"),
        ("ETANOL", "ETANOL"),
        ("DIESEL", "DIESEL"),
        ("DIESEL S10", "DIESEL S10"),
    ],
)
def test_known_products(db: Database, product: str, cleaned: str) -> None:
    found = db.clean("produto, fora_do_escopo, motivo", {"produto": product})
    assert found == [(cleaned, False, None)]


@pytest.mark.parametrize("product", ["QUEROSENE", "GASOLINA PREMIUM", *EMPTY])
def test_unknown_product_is_rejected(db: Database, product: str | None) -> None:
    found = db.clean("fora_do_escopo, motivo", {"produto": product})
    assert found == [(False, "produto_desconhecido")]


@pytest.mark.parametrize("product", ["GNV", "GLP", " gnv "])
def test_out_of_scope_has_no_reason_even_when_invalid(db: Database, product: str) -> None:
    broken = dict.fromkeys(VALID, None) | {"estado_sigla": "SP", "produto": product}
    found = db.clean(
        "fora_do_escopo, motivo", {"produto": product, "unidade_de_medida": "R$ / m³"}, broken
    )
    assert found == [(True, None)] * 2


# L4
@pytest.mark.parametrize(
    ("cnpj", "cleaned"),
    [
        (" 11.222.333/0001-44", "11222333000144"),
        ("01.222.333/0001-44", "01222333000144"),
        ("00000000000101", "00000000000101"),
        ("12.abc.345/01de-35", "12ABC34501DE35"),
    ],
)
def test_valid_cnpj(db: Database, cnpj: str, cleaned: str) -> None:
    assert db.clean("cnpj, motivo", {"cnpj_da_revenda": cnpj}) == [(cleaned, None)]


@pytest.mark.parametrize(
    "cnpj",
    [
        pytest.param("1.222.333/0001-44", id="13 caracteres"),
        pytest.param("011.222.333/0001-44", id="15 caracteres"),
        pytest.param("11.222.333/0001-4A", id="letra no digito verificador"),
        pytest.param("11.222.333/000É-44", id="letra acentuada"),
        pytest.param("11.222.333/0001É-44", id="letra acentuada a mais"),
        pytest.param("../-", id="so pontuacao"),
        *EMPTY,
    ],
)
def test_invalid_cnpj(db: Database, cnpj: str | None) -> None:
    assert db.clean("cnpj, motivo", {"cnpj_da_revenda": cnpj}) == [(None, "cnpj_invalido")]


# L5
@pytest.mark.parametrize(
    ("text", "parsed"), [("31/01/2026", date(2026, 1, 31)), ("29/02/2028", date(2028, 2, 29))]
)
def test_valid_date(db: Database, text: str, parsed: date) -> None:
    assert db.clean("data_coleta, motivo", {"data_da_coleta": text}) == [(parsed, None)]


@pytest.mark.parametrize(
    "text",
    [
        "31/02/2026",
        "29/02/2026",
        "01/13/2026",
        "00/01/2026",
        "5/1/2026",
        "05/01/26",
        "2026-01-05",
        "05/01/2026 10:00",
        "abc",
        *EMPTY,
    ],
)
def test_invalid_date(db: Database, text: str | None) -> None:
    found = db.clean("data_coleta, motivo", {"data_da_coleta": text})
    assert found == [(None, "data_invalida")]


# L6 e L9
@pytest.mark.parametrize(
    ("text", "value", "reason"),
    [
        ("7,29", "7.29", None),
        ("4.17", "4.17", None),
        ("7", "7", None),
        ("7,2", "7.2", None),
        ("7,299", "7.299", None),
        # Sem vírgula, o ponto é decimal, mesmo com três casas.
        ("1.234", "1.234", None),
        ("1.234,56", "1234.56", "valor_implausivel"),
        ("1.234.567,89", "1234567.89", "valor_implausivel"),
        ("72,90", "72.9", "valor_implausivel"),
        # Extremos da faixa.
        ("1,00", "1", None),
        ("20,00", "20", None),
        ("0,99", "0.99", "valor_implausivel"),
        ("20,01", "20.01", "valor_implausivel"),
        ("0,999", "0.999", "valor_implausivel"),
        ("20,001", "20.001", "valor_implausivel"),
        # Caro, mas plausível: é o que o painel procura.
        ("19,99", "19.99", None),
        ("0", "0", "valor_invalido"),
        ("0,00", "0", "valor_invalido"),
    ],
)
def test_value_is_read_and_judged(db: Database, text: str, value: str, reason: str | None) -> None:
    found = db.clean("valor_venda, motivo", {"valor_de_venda": text})
    assert found == [(Decimal(value), reason)]


@pytest.mark.parametrize(
    "text",
    [
        "abc",
        "-7,29",
        "-1",
        "+5",
        "1e1",
        "7,2999",
        "7.2999",
        "1.2,50",
        "1234.567,89",
        "1.2.3",
        "7,2,9",
        "7, 29",
        "R$ 7,29",
        ",50",
        "5,",
        "9" * 40,
        *EMPTY,
    ],
)
def test_invalid_value(db: Database, text: str | None) -> None:
    found = db.clean("valor_venda, motivo", {"valor_de_venda": text})
    assert found == [(None, "valor_invalido")]


def test_plausible_range_comes_from_the_parameters(db: Database) -> None:
    db.fill({"valor_de_venda": "4,99"}, {"valor_de_venda": "5,00"}, {"valor_de_venda": "6,01"})
    limits = {"min_plausible_price": Decimal("5"), "max_plausible_price": Decimal("6.00")}
    db.run(Parameters(**(vars(PARAMETERS) | limits)))
    assert db.query("SELECT motivo FROM staging.coletas ORDER BY linha") == [
        ("valor_implausivel",),
        (None,),
        ("valor_implausivel",),
    ]


# L7
@pytest.mark.parametrize("unit", ["R$ / litro", "r$/LITRO", f" R$  /{NBSP}Litro "])
def test_valid_unit(db: Database, unit: str) -> None:
    assert db.clean("motivo", {"unidade_de_medida": unit}) == [(None,)]


@pytest.mark.parametrize("unit", ["R$ / m³", "R$ / 13kg", "litro", *EMPTY])
def test_invalid_unit(db: Database, unit: str | None) -> None:
    assert db.clean("motivo", {"unidade_de_medida": unit}) == [("unidade_invalida",)]


# L8
@pytest.mark.parametrize("column", ["municipio", "revenda"])
@pytest.mark.parametrize("empty", EMPTY)
def test_required_text_missing(db: Database, column: str, empty: str | None) -> None:
    assert db.clean("motivo", {column: empty}) == [("campo_obrigatorio_ausente",)]


# L10
@pytest.mark.parametrize("empty", EMPTY)
def test_missing_brand_is_labelled(db: Database, empty: str | None) -> None:
    assert db.clean("bandeira, motivo", {"bandeira": empty}) == [("NAO INFORMADA", None)]


# Cada campo inválido, na ordem das regras do SPEC. Unidade e município vêm antes da faixa.
INVALID_IN_ORDER = [
    ("produto_desconhecido", {"produto": "QUEROSENE"}),
    ("cnpj_invalido", {"cnpj_da_revenda": "123"}),
    ("data_invalida", {"data_da_coleta": "31/02/2026"}),
    ("valor_invalido", {"valor_de_venda": "abc"}),
    ("unidade_invalida", {"unidade_de_medida": "R$ / m³"}),
    ("campo_obrigatorio_ausente", {"municipio": None}),
    ("valor_implausivel", {"valor_de_venda": "72,90"}),
]


def test_reason_is_the_first_rule_that_failed(db: Database) -> None:
    changes = []
    for start in range(len(INVALID_IN_ORDER)):
        change: dict[str, str | None] = {}
        # Do último para o primeiro: valor_invalido e valor_implausivel usam o mesmo campo.
        for _, invalid in reversed(INVALID_IN_ORDER[start:]):
            change |= invalid
        changes.append(change)
    assert len(changes[0]) == 6

    assert db.clean("motivo", *changes) == [(reason,) for reason, _ in INVALID_IN_ORDER]


def test_staging_invariants(db: Database) -> None:
    wrong = [None, "", "abc", "GNV", "0", "-1", "31/02/2026", f"{NBSP}\t"]
    changes = [{column: value} for column in VALID for value in wrong]
    changes += [{"produto": "GNV", column: None} for column in VALID if column != "produto"]
    changes += [{}, dict.fromkeys(VALID, None), dict.fromkeys(VALID, "")]
    db.fill(*changes)
    db.run()

    assert db.query("SELECT count(*) FROM staging.coletas") == [(len(changes),)]
    assert db.query(
        "SELECT count(*) FROM raw.coletas ANTI JOIN staging.coletas USING (arquivo_origem, linha)"
    ) == [(0,)]
    assert db.query(
        "SELECT count(*) FROM staging.coletas "
        "WHERE fora_do_escopo IS NULL OR (fora_do_escopo AND motivo IS NOT NULL)"
    ) == [(0,)]
    valid = "FROM staging.coletas WHERE NOT fora_do_escopo AND motivo IS NULL"
    assert db.query(f"SELECT count(*) > 0 {valid}") == [(True,)]
    assert db.query(
        f"SELECT count(*) {valid} AND (cnpj IS NULL OR data_coleta IS NULL OR valor_venda IS NULL "
        "OR produto IS NULL OR unidade IS NULL OR municipio IS NULL OR nome IS NULL)"
    ) == [(0,)]


def test_running_twice_gives_the_same_result(db: Database) -> None:
    changes = [change for _, change in INVALID_IN_ORDER]
    first = db.clean("*", {}, {"produto": "GNV"}, *changes)
    db.run()
    assert db.query("SELECT * FROM staging.coletas ORDER BY linha") == first
