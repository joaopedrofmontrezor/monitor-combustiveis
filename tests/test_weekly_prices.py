"""Tabelas semanais do schema analise. Os valores esperados foram calculados à mão."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from sql_database import PARAMETERS, Database, copy_sql_until

TABLES = ("semanas", "precos_estado", "precos_cidade")
PRICE_TABLES = ("precos_estado", "precos_cidade")

# Semanas de janeiro de 2026. A de 28/12 é incompleta se só janeiro foi carregado.
WEEK_1 = date(2026, 1, 4)
WEEK_2 = date(2026, 1, 11)
WEEK_3 = date(2026, 1, 18)


class Prices:
    """Coletas fictícias, cada uma no arquivo do seu mês."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.line = 0

    def add(
        self, day: date, station: int, price: str, city: str = "A", product: str = "ETANOL"
    ) -> None:
        self.line += 1
        change = {
            "cnpj_da_revenda": f"00.000.000/{station:04}-00",
            "municipio": f"CIDADE {city}",
            "produto": product,
            "data_da_coleta": f"{day:%d/%m/%Y}",
            "valor_de_venda": price.replace(".", ","),
        }
        self.db.insert(f"{day:%Y-%m}_a.csv", self.line, change)

    def run(self) -> None:
        self.db.run()

    def query(self, sql: str) -> list[tuple]:
        return self.db.query(sql)

    def variations(self, table: str) -> dict[date, float | None]:
        """Variação por semana, para os testes com uma só cidade e um só produto."""
        rows = self.query(f"SELECT semana_inicio, variacao_pct FROM analise.{table}")
        found = dict(rows)
        assert len(found) == len(rows)
        return found


@pytest.fixture(scope="module")
def sql_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return copy_sql_until("08_analise_precos.sql", tmp_path_factory.mktemp("sql"))


@pytest.fixture
def prices(sql_dir: Path) -> Iterator[Prices]:
    with duckdb.connect() as connection:
        yield Prices(Database(connection, sql_dir))


# Estrutura
def test_columns_and_types(prices: Prices) -> None:
    prices.run()
    found = {
        table: prices.query(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE "
            f"table_schema = 'analise' AND table_name = '{table}' ORDER BY ordinal_position"
        )
        for table in TABLES
    }
    numbers = [
        ("preco_medio", "DOUBLE", "NO"),
        ("preco_mediano", "DECIMAL(10,6)", "NO"),
        ("preco_minimo", "DECIMAL(10,6)", "NO"),
        ("preco_maximo", "DECIMAL(10,6)", "NO"),
        ("quantidade_postos", "BIGINT", "NO"),
        ("variacao_pct", "DOUBLE", "YES"),
    ]
    assert found == {
        "semanas": [
            ("semana_inicio", "DATE", "NO"),
            ("completa", "BOOLEAN", "NO"),
            ("mistura_gasolina", "VARCHAR", "NO"),
        ],
        "precos_estado": [
            ("semana_inicio", "DATE", "NO"),
            ("uf", "VARCHAR", "NO"),
            ("produto_id", "INTEGER", "NO"),
            *numbers,
        ],
        "precos_cidade": [
            ("semana_inicio", "DATE", "NO"),
            ("municipio_id", "INTEGER", "NO"),
            ("produto_id", "INTEGER", "NO"),
            *numbers,
            ("entra_no_ranking", "BOOLEAN", "NO"),
        ],
    }


@pytest.mark.parametrize("table", TABLES)
def test_primary_keys_are_enforced(prices: Prices, table: str) -> None:
    prices.add(date(2026, 1, 5), 1, "4.00")
    prices.run()
    with pytest.raises(duckdb.ConstraintException, match="(?i)primary key"):
        prices.query(f"INSERT INTO analise.{table} SELECT * FROM analise.{table}")


@pytest.mark.parametrize("table", TABLES)
def test_no_prices_give_empty_tables(prices: Prices, table: str) -> None:
    prices.run()
    assert prices.query(f"SELECT * FROM analise.{table}") == []


# Semana completa
def completeness(prices: Prices) -> dict[date, bool]:
    prices.run()
    return dict(prices.query("SELECT semana_inicio, completa FROM analise.semanas"))


def test_month_ending_on_saturday_has_a_complete_last_week(prices: Prices) -> None:
    # Fevereiro de 2026 vai de um domingo a um sábado. A última coleta é na sexta, 27.
    prices.add(date(2026, 2, 2), 1, "4.00")
    prices.add(date(2026, 2, 27), 1, "4.00")
    assert completeness(prices) == {date(2026, 2, 1): True, date(2026, 2, 22): True}


def test_week_across_two_loaded_months_is_complete(prices: Prices) -> None:
    # A semana vai de 29/03 a 04/04, e a única coleta de abril é em outra semana.
    prices.add(date(2026, 3, 30), 1, "4.00")
    prices.add(date(2026, 4, 15), 1, "4.00")
    assert completeness(prices)[date(2026, 3, 29)] is True


@pytest.mark.parametrize(
    "day",
    [
        pytest.param(date(2026, 3, 30), id="falta o mes do sabado"),
        pytest.param(date(2026, 4, 1), id="falta o mes do domingo"),
    ],
)
def test_week_across_a_missing_month_is_incomplete(prices: Prices, day: date) -> None:
    prices.add(day, 1, "4.00")
    assert completeness(prices) == {date(2026, 3, 29): False}


# Mistura da gasolina
def test_blend_is_the_one_with_most_days_in_the_week(prices: Prices) -> None:
    # Na semana de 26/07, seis dias são E30 e só o sábado, 01/08, é E32.
    for day in (date(2026, 7, 20), date(2026, 7, 27), date(2026, 8, 3)):
        prices.add(day, 1, "4.00")
    prices.run()
    assert prices.query(
        "SELECT semana_inicio, mistura_gasolina FROM analise.semanas ORDER BY semana_inicio"
    ) == [
        (date(2026, 7, 19), "E30"),
        (date(2026, 7, 26), "E30"),
        (date(2026, 8, 2), "E32"),
    ]


# Médias
@pytest.mark.parametrize("table", PRICE_TABLES)
def test_station_surveyed_twice_counts_once(prices: Prices, table: str) -> None:
    # Posto 1: (5,00 + 6,00) / 2 = 5,50. Entre postos: (5,50 + 6,50) / 2 = 6,00.
    # Contando as três coletas, a média seria 5,83 e o mínimo, 5,00.
    prices.add(date(2026, 1, 5), 1, "5.00")
    prices.add(date(2026, 1, 7), 1, "6.00")
    prices.add(date(2026, 1, 6), 2, "6.50")
    prices.run()
    assert prices.query(
        "SELECT preco_medio, preco_mediano, preco_minimo, preco_maximo, quantidade_postos "
        f"FROM analise.{table}"
    ) == [(6.0, Decimal("6"), Decimal("5.5"), Decimal("6.5"), 2)]


def test_state_average_is_between_stations_not_cities(prices: Prices) -> None:
    # Estado: (6,00 + 5,00 + 5,00 + 5,00) / 4 = 5,25. A média das cidades seria 5,50.
    prices.add(date(2026, 1, 5), 1, "6.00", city="A")
    for station in (2, 3, 4):
        prices.add(date(2026, 1, 5), station, "5.00", city="B")
    prices.run()
    assert prices.query("SELECT uf, preco_medio, quantidade_postos FROM analise.precos_estado") == [
        ("SP", 5.25, 4)
    ]
    assert prices.query(
        "SELECT preco_medio, quantidade_postos FROM analise.precos_cidade ORDER BY municipio_id"
    ) == [(6.0, 1), (5.0, 3)]


@pytest.mark.parametrize(
    ("values", "average", "middle"),
    [
        # (5,00 + 5,10 + 5,80) / 3 = 5,30.
        (["5.80", "5.00", "5.10"], 5.3, "5.1"),
        # O meio tem 4 casas, uma a mais que valor_venda.
        (["6.199", "6.200"], 6.1995, "6.1995"),
    ],
)
def test_average_and_median(prices: Prices, values: list[str], average: float, middle: str) -> None:
    for station, value in enumerate(values, start=1):
        prices.add(date(2026, 1, 5), station, value)
    prices.run()
    for table in PRICE_TABLES:
        assert prices.query(f"SELECT preco_medio, preco_mediano FROM analise.{table}") == [
            (pytest.approx(average, abs=1e-9), Decimal(middle))
        ]


def test_products_are_not_mixed(prices: Prices) -> None:
    prices.add(date(2026, 1, 5), 1, "4.00", product="ETANOL")
    prices.add(date(2026, 1, 5), 1, "6.00", product="GASOLINA")
    prices.add(date(2026, 1, 5), 1, "7.00", product="GASOLINA ADITIVADA")
    prices.run()
    for table in PRICE_TABLES:
        assert prices.query(
            f"SELECT produto_id, preco_medio FROM analise.{table} ORDER BY produto_id"
        ) == [(1, 6.0), (2, 7.0), (3, 4.0)]


# Variação
@pytest.mark.parametrize("table", PRICE_TABLES)
def test_variation_is_a_fraction(prices: Prices, table: str) -> None:
    # 4,00 para 4,20 é +5%, e 4,20 para 3,99 é -5%. O preço igual dá zero, não nulo.
    for week, price in enumerate(["4.00", "4.20", "3.99", "3.99"]):
        prices.add(date(2026, 1, 5) + timedelta(weeks=week), 1, price)
    prices.run()
    assert prices.variations(table) == {
        WEEK_1: None,
        WEEK_2: pytest.approx(0.05),
        WEEK_3: pytest.approx(-0.05),
        date(2026, 1, 25): 0.0,
    }


def test_variation_is_null_when_the_week_is_missing_for_that_group(prices: Prices) -> None:
    # A semana 2 existe, mas só na cidade B. A cidade A não é comparada com a semana 1.
    for day, station, city in [
        (date(2026, 1, 5), 1, "A"),
        (date(2026, 1, 19), 1, "A"),
        (date(2026, 1, 12), 2, "B"),
        (date(2026, 1, 19), 2, "B"),
    ]:
        prices.add(day, station, "4.00", city=city)
    # No estado, falta a semana 2 do diesel.
    prices.add(date(2026, 1, 5), 1, "6.00", product="DIESEL")
    prices.add(date(2026, 1, 19), 1, "6.00", product="DIESEL")
    prices.run()
    assert prices.query(
        "SELECT c.nome, p.semana_inicio, p.variacao_pct FROM analise.precos_cidade AS p "
        "JOIN modelo.municipios AS c USING (municipio_id) WHERE produto_id = 3 ORDER BY ALL"
    ) == [
        ("CIDADE A", WEEK_1, None),
        ("CIDADE A", WEEK_3, None),
        ("CIDADE B", WEEK_2, None),
        ("CIDADE B", WEEK_3, 0.0),
    ]
    assert prices.query(
        "SELECT semana_inicio, variacao_pct FROM analise.precos_estado "
        "WHERE produto_id = 4 ORDER BY semana_inicio"
    ) == [(WEEK_1, None), (WEEK_3, None)]


@pytest.mark.parametrize("table", PRICE_TABLES)
def test_variation_is_null_in_an_incomplete_week(prices: Prices, table: str) -> None:
    # Só março foi carregado: a semana de 29/03 vai até 04/04.
    for day in (date(2026, 3, 17), date(2026, 3, 24), date(2026, 3, 31)):
        prices.add(day, 1, "4.00")
    prices.run()
    assert prices.variations(table) == {
        date(2026, 3, 15): None,
        date(2026, 3, 22): 0.0,
        date(2026, 3, 29): None,
    }


@pytest.mark.parametrize("table", PRICE_TABLES)
def test_variation_is_null_after_an_incomplete_week(prices: Prices, table: str) -> None:
    # Só janeiro foi carregado: a semana de 28/12 tem preço em 02/01, mas é incompleta.
    for day in (date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 12)):
        prices.add(day, 1, "4.00")
    prices.run()
    assert prices.variations(table) == {date(2025, 12, 28): None, WEEK_1: None, WEEK_2: 0.0}


# Ranking
def test_ranking_needs_three_stations_and_keeps_small_cities(prices: Prices) -> None:
    for station in (1, 2):
        prices.add(date(2026, 1, 5), station, "4.00", city="A")
    for station in (3, 4, 5):
        prices.add(date(2026, 1, 5), station, "4.00", city="B")
    sql = (
        "SELECT quantidade_postos, entra_no_ranking FROM analise.precos_cidade "
        "ORDER BY municipio_id"
    )
    prices.run()
    assert prices.query(sql) == [(2, False), (3, True)]
    # O mínimo vem da configuração.
    prices.db.run(replace(PARAMETERS, ranking_min_stations=2))
    assert prices.query(sql) == [(2, True), (3, True)]


def test_station_surveyed_three_times_is_still_one_station(prices: Prices) -> None:
    for day in (5, 6, 7):
        prices.add(date(2026, 1, day), 1, "4.00")
    prices.run()
    assert prices.query(
        "SELECT quantidade_postos, entra_no_ranking FROM analise.precos_cidade"
    ) == [(1, False)]


def test_incomplete_week_is_out_of_the_ranking(prices: Prices) -> None:
    for station in (1, 2, 3):
        prices.add(date(2026, 1, 2), station, "4.00")
        prices.add(date(2026, 1, 5), station, "4.00")
    prices.run()
    assert prices.query(
        "SELECT semana_inicio, quantidade_postos, entra_no_ranking FROM analise.precos_cidade "
        "ORDER BY semana_inicio"
    ) == [(date(2025, 12, 28), 3, False), (WEEK_1, 3, True)]


# Estado e cidades juntos
def fill_several_cities(prices: Prices) -> None:
    """Quatro cidades, com 1 a 6 postos, em quatro semanas e dois produtos."""
    station = 0
    for city, size in [("A", 1), ("B", 2), ("C", 4), ("D", 6)]:
        for _ in range(size):
            station += 1
            for week in range(4):
                # Alguns postos faltam em algumas semanas, como na amostra da ANP.
                if (station + week) % 5 == 0:
                    continue
                day = date(2026, 1, 5) + timedelta(weeks=week)
                cents = 400 + (station * 37 + week * 11) % 90
                prices.add(day, station, f"{cents / 100:.2f}", city=city)
                prices.add(day, station, f"{cents / 100 + 2:.2f}", city=city, product="GASOLINA")
                if station % 3 == 0:
                    later = day + timedelta(days=2)
                    prices.add(later, station, f"{cents / 100 + 0.07:.2f}", city=city)


CROSS_CHECK = """
WITH cidades AS (
    SELECT
        c.semana_inicio,
        m.uf,
        c.produto_id,
        sum(c.quantidade_postos) AS postos,
        sum(c.preco_medio * c.quantidade_postos) / sum(c.quantidade_postos) AS media,
        min(c.preco_minimo) AS minimo,
        max(c.preco_maximo) AS maximo
    FROM analise.precos_cidade AS c
    JOIN modelo.municipios AS m USING (municipio_id)
    GROUP BY ALL
)
SELECT
    count(*),
    count_if(e.quantidade_postos = c.postos),
    count_if(abs(e.preco_medio - c.media) <= 0.000001),
    count_if(e.preco_minimo = c.minimo AND e.preco_maximo = c.maximo)
FROM analise.precos_estado AS e
FULL JOIN cidades AS c USING (semana_inicio, uf, produto_id)
"""


def test_cities_add_up_to_the_state(prices: Prices) -> None:
    fill_several_cities(prices)
    prices.run()
    # Quatro semanas e dois produtos: as oito linhas passam nas três contas.
    assert prices.query(CROSS_CHECK) == [(8, 8, 8, 8)]


def test_running_twice_gives_the_same_result(prices: Prices) -> None:
    fill_several_cities(prices)
    results = []
    for _ in range(2):
        prices.run()
        results.append(
            {name: prices.query(f"SELECT * FROM analise.{name} ORDER BY ALL") for name in TABLES}
        )
    assert all(results[0].values())
    assert results[0] == results[1]
