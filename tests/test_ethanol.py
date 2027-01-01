"""Comparação entre etanol e gasolina comum. Os valores esperados foram calculados à mão."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from sql_database import PARAMETERS, Database, Prices, copy_sql_until, fill_several_cities

DAY = date(2026, 1, 5)
WEEK = date(2026, 1, 4)

# Para os testes que só olham os limites, um posto por produto basta.
ONE_STATION = replace(PARAMETERS, ethanol_min_stations=1)


@pytest.fixture(scope="module")
def sql_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return copy_sql_until("09_analise_etanol_gasolina.sql", tmp_path_factory.mktemp("sql"))


@pytest.fixture
def prices(sql_dir: Path) -> Iterator[Prices]:
    with duckdb.connect() as connection:
        yield Prices(Database(connection, sql_dir))


def add_city(prices: Prices, city: str, ethanol: list[str], gasoline: list[str]) -> None:
    """Um posto para cada preço. Os números dos postos não se repetem entre as cidades."""
    for product, values in (("ETANOL", ethanol), ("GASOLINA", gasoline)):
        for value in values:
            prices.add(DAY, prices.line + 1, value, city=city, product=product)


def bands(prices: Prices) -> dict[str, str | None]:
    rows = prices.query(
        "SELECT m.nome, e.faixa FROM analise.etanol_gasolina AS e "
        "JOIN modelo.municipios AS m USING (municipio_id)"
    )
    found = {name.removeprefix("CIDADE "): band for name, band in rows}
    assert len(found) == len(rows)
    return found


# Estrutura
def test_columns_and_types(prices: Prices) -> None:
    prices.run()
    assert prices.query(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'analise' AND table_name = 'etanol_gasolina' "
        "ORDER BY ordinal_position"
    ) == [
        ("semana_inicio", "DATE", "NO"),
        ("municipio_id", "INTEGER", "NO"),
        ("preco_etanol", "DOUBLE", "NO"),
        ("preco_gasolina", "DOUBLE", "NO"),
        ("postos_etanol", "BIGINT", "NO"),
        ("postos_gasolina", "BIGINT", "NO"),
        ("relacao", "DOUBLE", "YES"),
        ("faixa", "VARCHAR", "YES"),
    ]


def test_primary_key_is_enforced(prices: Prices) -> None:
    add_city(prices, "A", ["4.00"], ["6.00"])
    prices.run()
    with pytest.raises(duckdb.ConstraintException, match="(?i)primary key"):
        prices.query("INSERT INTO analise.etanol_gasolina SELECT * FROM analise.etanol_gasolina")


# Limites
@pytest.mark.parametrize(
    ("ethanol", "gasoline", "band"),
    [
        pytest.param("4.200", "6.000", "COMPENSA", id="0.70"),
        pytest.param("7.001", "10.000", "DEPENDE DO CARRO", id="0.7001"),
        pytest.param("4.500", "6.000", "DEPENDE DO CARRO", id="0.75"),
        pytest.param("7.501", "10.000", "GASOLINA", id="0.7501"),
        pytest.param("3.000", "6.000", "COMPENSA", id="0.50"),
        pytest.param("6.600", "6.000", "GASOLINA", id="1.10"),
    ],
)
def test_band_limits(prices: Prices, ethanol: str, gasoline: str, band: str) -> None:
    add_city(prices, "A", [ethanol], [gasoline])
    prices.run(ONE_STATION)
    assert bands(prices) == {"A": band}


@pytest.mark.parametrize(
    ("limit", "at_limit", "above"),
    [
        (Decimal("0.70"), "COMPENSA", "DEPENDE DO CARRO"),
        (Decimal("0.75"), "DEPENDE DO CARRO", "GASOLINA"),
    ],
)
def test_exact_ratio_at_many_prices(
    prices: Prices, limit: Decimal, at_limit: str, above: str
) -> None:
    # Gasolina de 4,00 a 7,96, de 4 em 4 centavos: nos dois limites, o etanol exato tem até
    # 3 casas. Com a divisão em DOUBLE, parte destes preços passaria do limite.
    expected = {}
    wrong_in_double = 0
    for cents in range(400, 800, 4):
        gasoline = Decimal(cents) / 100
        ethanol = gasoline * limit
        add_city(prices, f"{cents} EXATA", [f"{ethanol:.3f}"], [f"{gasoline}"])
        add_city(prices, f"{cents} ACIMA", [f"{ethanol + Decimal('0.001'):.3f}"], [f"{gasoline}"])
        expected |= {f"{cents} EXATA": at_limit, f"{cents} ACIMA": above}
        wrong_in_double += float(ethanol) / float(gasoline) > float(limit)
    assert wrong_in_double > 0
    prices.run(ONE_STATION)
    assert bands(prices) == expected


def test_limits_with_four_decimal_places(prices: Prices) -> None:
    for city, ethanol in [("A", "2.810"), ("B", "2.811"), ("C", "3.010"), ("D", "3.011")]:
        add_city(prices, city, [ethanol], ["4.000"])
    prices.run(
        replace(
            ONE_STATION,
            ethanol_worth_limit=Decimal("0.7025"),
            ethanol_depends_limit=Decimal("0.7525"),
        )
    )
    assert bands(prices) == {
        "A": "COMPENSA",
        "B": "DEPENDE DO CARRO",
        "C": "DEPENDE DO CARRO",
        "D": "GASOLINA",
    }


def test_city_with_many_stations(prices: Prices) -> None:
    # 5.000 postos por produto, no maior preço aceito. Na cidade B, um único posto cobra
    # R$ 0,001 a mais, e a relação passa do limite em 0,00000001.
    add_city(prices, "A", ["14.050"], ["20.000"])
    add_city(prices, "B", ["14.050"], ["20.000"])
    prices.query(
        "INSERT INTO raw.coletas SELECT coletas.* REPLACE ("
        "format('{:08d}{:04d}00', n, linha) AS cnpj_da_revenda, n * 10 + linha AS linha) "
        "FROM raw.coletas CROSS JOIN range(1, 5000) AS copias (n)"
    )
    prices.query(
        "UPDATE raw.coletas SET valor_de_venda = '14,051' "
        "WHERE linha = (SELECT max(linha) FROM raw.coletas "
        "WHERE municipio = 'CIDADE B' AND produto = 'ETANOL')"
    )
    prices.run(replace(PARAMETERS, ethanol_worth_limit=Decimal("0.7025")))
    assert prices.query(
        "SELECT postos_etanol, postos_gasolina, faixa FROM analise.etanol_gasolina "
        "ORDER BY municipio_id"
    ) == [(5000, 5000, "COMPENSA"), (5000, 5000, "DEPENDE DO CARRO")]


def test_limits_come_from_the_configuration(prices: Prices) -> None:
    add_city(prices, "A", ["4.320"], ["6.000"])  # 0,72
    add_city(prices, "B", ["4.680"], ["6.000"])  # 0,78
    prices.run(ONE_STATION)
    assert bands(prices) == {"A": "DEPENDE DO CARRO", "B": "GASOLINA"}
    prices.run(replace(ONE_STATION, ethanol_worth_limit=Decimal("0.72")))
    assert bands(prices) == {"A": "COMPENSA", "B": "GASOLINA"}
    prices.run(replace(ONE_STATION, ethanol_depends_limit=Decimal("0.78")))
    assert bands(prices) == {"A": "DEPENDE DO CARRO", "B": "DEPENDE DO CARRO"}


# Médias
def test_different_number_of_stations_in_each_product(prices: Prices) -> None:
    # Etanol: (4,10 + 4,20 + 4,20 + 4,30) / 4 = 4,20.
    # Gasolina: (5,80 + 5,90 + 6,00 + 6,10 + 6,20) / 5 = 6,00. Relação: 0,70.
    add_city(
        prices,
        "A",
        ["4.10", "4.20", "4.20", "4.30"],
        ["5.80", "5.90", "6.00", "6.10", "6.20"],
    )
    prices.run()
    assert prices.query("SELECT * EXCLUDE (municipio_id) FROM analise.etanol_gasolina") == [
        (WEEK, 4.2, 6.0, 4, 5, pytest.approx(0.7), "COMPENSA")
    ]


def test_premium_gasoline_is_ignored(prices: Prices) -> None:
    add_city(prices, "A", ["4.20"], ["6.00"])
    prices.add(DAY, 9, "9.00", city="A", product="GASOLINA ADITIVADA")
    # Sem gasolina comum, a aditivada não entra no lugar dela.
    prices.add(DAY, 10, "4.20", city="B")
    prices.add(DAY, 10, "6.00", city="B", product="GASOLINA ADITIVADA")
    prices.run(ONE_STATION)
    assert bands(prices) == {"A": "COMPENSA"}
    assert prices.query("SELECT preco_gasolina FROM analise.etanol_gasolina") == [(6.0,)]


# Mínimo de postos
def test_minimum_stations_in_both_products(prices: Prices) -> None:
    for city, ethanol, gasoline in [("A", 3, 3), ("B", 2, 3), ("C", 3, 2), ("D", 4, 4)]:
        add_city(prices, city, ["4.20"] * ethanol, ["6.00"] * gasoline)
    prices.run(replace(PARAMETERS, ethanol_min_stations=3))
    assert bands(prices) == {"A": "COMPENSA", "B": None, "C": None, "D": "COMPENSA"}
    # Abaixo do mínimo, os preços e as quantidades continuam na tabela, mas a relação não.
    assert prices.query(
        "SELECT preco_etanol, preco_gasolina, postos_etanol, postos_gasolina, relacao "
        "FROM analise.etanol_gasolina ORDER BY municipio_id LIMIT 1 OFFSET 1"
    ) == [(4.2, 6.0, 2, 3, None)]
    # O mínimo vem de [etanol], e não de [ranking], que continua em 3.
    prices.run(replace(PARAMETERS, ethanol_min_stations=4))
    assert bands(prices) == {"A": None, "B": None, "C": None, "D": "COMPENSA"}


def test_ratio_and_band_are_null_together(prices: Prices) -> None:
    fill_several_cities(prices)
    prices.run()
    assert sorted(
        prices.query("SELECT DISTINCT relacao IS NULL, faixa IS NULL FROM analise.etanol_gasolina")
    ) == [(False, False), (True, True)]


@pytest.mark.parametrize("change", ["relacao = NULL", "faixa = NULL"])
def test_table_refuses_only_one_of_them_null(prices: Prices, change: str) -> None:
    add_city(prices, "A", ["4.20"], ["6.00"])
    prices.run(ONE_STATION)
    with pytest.raises(duckdb.ConstraintException, match="CHECK"):
        prices.query(f"UPDATE analise.etanol_gasolina SET {change}")


def test_incomplete_week_also_has_a_band(prices: Prices) -> None:
    # Só janeiro foi carregado: a semana de 28/12 é incompleta. Quem filtra é o painel.
    prices.add(date(2026, 1, 2), 1, "4.20")
    prices.add(date(2026, 1, 2), 1, "6.00", product="GASOLINA")
    prices.run(ONE_STATION)
    assert prices.query(
        "SELECT semana_inicio, completa, faixa FROM analise.etanol_gasolina "
        "JOIN analise.semanas USING (semana_inicio)"
    ) == [(date(2025, 12, 28), False, "COMPENSA")]


# Coerência com precos_cidade
def test_same_rows_and_values_as_city_prices(prices: Prices) -> None:
    fill_several_cities(prices)
    # Cidades com um produto só não têm o que comparar.
    prices.add(DAY, 90, "4.00", city="SO ETANOL")
    prices.add(DAY, 91, "6.00", city="SO GASOLINA", product="GASOLINA")
    prices.run()
    # Os ids dos produtos são fixos: 1 é GASOLINA COMUM e 3 é ETANOL.
    both = prices.query(
        "SELECT semana_inicio, municipio_id, e.preco_medio, g.preco_medio, "
        "e.quantidade_postos, g.quantidade_postos "
        "FROM (FROM analise.precos_cidade WHERE produto_id = 3) AS e "
        "JOIN (FROM analise.precos_cidade WHERE produto_id = 1) AS g "
        "USING (semana_inicio, municipio_id) ORDER BY ALL"
    )
    assert len({city for _, city, *_ in both}) == 4
    # Igualdade exata, sem tolerância. Linha a mais, a menos ou repetida também falha.
    assert (
        prices.query(
            "SELECT semana_inicio, municipio_id, preco_etanol, preco_gasolina, "
            "postos_etanol, postos_gasolina FROM analise.etanol_gasolina ORDER BY ALL"
        )
        == both
    )


def test_running_twice_gives_the_same_result(prices: Prices) -> None:
    fill_several_cities(prices)
    results = []
    for _ in range(2):
        prices.run()
        results.append(prices.query("SELECT * FROM analise.etanol_gasolina ORDER BY ALL"))
    assert results[0]
    assert results[0] == results[1]
