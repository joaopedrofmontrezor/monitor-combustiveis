from collections import Counter
from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path

import pytest

from monitor.config import ConfigError, load_config

SOURCES = """\
ufs = ["SP", "RJ"]
inicio = "2025-12"
fim = "2026-01"
url_base = "https://www.gov.br/teste/"

[gasolina-etanol]
"2025-12" = "ge-12.csv"
"2026-01" = "ge-01"

[diesel-gnv]
"2025-12" = "dg-12.csv"
"2026-01" = "dg-01.csv"
"""

PARAMETERS = """\
[limpeza]
valor_minimo = "1.00"
valor_maximo = "20.00"

[ranking]
minimo_postos = 3

[etanol]
minimo_postos = 4
limite_compensa = "0.70"
limite_depende = "0.75"

[postos]
minimo_postos = 5
diferenca_muito_acima = "0.05"
"""


def write_config(folder: Path, sources: str = SOURCES, parameters: str = PARAMETERS) -> Path:
    (folder / "fontes.toml").write_text(sources, encoding="utf-8")
    (folder / "parametros.toml").write_text(parameters, encoding="utf-8")
    return folder


def change(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"trecho ausente ou repetido na configuração de teste: {old}"
    return text.replace(old, new)


def error_from(folder: Path) -> str:
    with pytest.raises(ConfigError) as error_info:
        load_config(folder)
    return str(error_info.value)


def sources_error(folder: Path, old: str, new: str) -> str:
    return error_from(write_config(folder, sources=change(SOURCES, old, new)))


def parameters_error(folder: Path, old: str, new: str) -> str:
    return error_from(write_config(folder, parameters=change(PARAMETERS, old, new)))


def test_repository_config_lists_24_files_with_literal_urls() -> None:
    sources = load_config().sources

    assert len(sources.files) == 24
    assert Counter(file.group for file in sources.files) == {
        "gasolina-etanol": 12,
        "diesel-gnv": 12,
    }
    urls = {file.filename: file.url for file in sources.files}
    base = (
        "https://www.gov.br/anp/pt-br/centrais-de-conteudo/dados-abertos/arquivos/shpc/dsan/2026/"
    )
    assert urls["2026-02_gasolina-etanol.csv"] == (
        base + "02-cados-abertos-preco-gasolina-etanol.csv"
    )
    assert urls["2026-04_gasolina-etanol.csv"] == (base + "04-dados-abertos-precos-gasolina-etanol")
    assert urls["2026-04_diesel-gnv.csv"] == base + "04-dados-abertos-precos-diesel-gnv"


def test_valid_config_is_loaded(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path))

    sources = config.sources
    assert sources.ufs == ("SP", "RJ")
    assert (sources.start_month, sources.end_month) == ("2025-12", "2026-01")
    assert [file.filename for file in sources.files] == [
        "2025-12_gasolina-etanol.csv",
        "2026-01_gasolina-etanol.csv",
        "2025-12_diesel-gnv.csv",
        "2026-01_diesel-gnv.csv",
    ]
    january = sources.files[1]
    assert (january.month, january.group) == ("2026-01", "gasolina-etanol")
    assert january.url == "https://www.gov.br/teste/ge-01"

    parameters = config.parameters
    assert parameters.min_plausible_price == Decimal("1.00")
    assert parameters.max_plausible_price == Decimal("20.00")
    assert parameters.ranking_min_stations == 3
    assert parameters.ethanol_min_stations == 4
    assert parameters.ethanol_worth_limit == Decimal("0.70")
    assert parameters.ethanol_depends_limit == Decimal("0.75")
    assert parameters.city_min_stations == 5
    assert parameters.far_above_ratio == Decimal("0.05")


def test_config_is_immutable(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path))

    assert isinstance(config.sources.ufs, tuple)
    assert isinstance(config.sources.files, tuple)
    hash(config)  # Falha se alguma coleção interna for mutável.
    for instance, field in [
        (config, "sources"),
        (config.sources, "ufs"),
        (config.sources.files[0], "url"),
        (config.parameters, "far_above_ratio"),
    ]:
        with pytest.raises(FrozenInstanceError):
            setattr(instance, field, None)


# Arquivos


@pytest.mark.parametrize("name", ["fontes.toml", "parametros.toml"])
def test_missing_file_fails(tmp_path: Path, name: str) -> None:
    (write_config(tmp_path) / name).unlink()

    message = error_from(tmp_path)
    assert name in message
    assert "não encontrado" in message


@pytest.mark.parametrize("name", ["fontes.toml", "parametros.toml"])
def test_malformed_toml_fails_with_position(tmp_path: Path, name: str) -> None:
    (write_config(tmp_path) / name).write_text("a = 1\nb = [\nc = 2\n", encoding="utf-8")

    message = error_from(tmp_path)
    assert f"{name}: TOML malformado na linha " in message


def test_file_not_in_utf8_fails(tmp_path: Path) -> None:
    (write_config(tmp_path) / "fontes.toml").write_bytes("# preço".encode("latin-1"))

    assert "fontes.toml: o arquivo precisa ser salvo em UTF-8" in error_from(tmp_path)


def test_unreadable_file_fails(tmp_path: Path) -> None:
    path = write_config(tmp_path) / "fontes.toml"
    path.unlink()
    path.mkdir()

    assert "fontes.toml: não foi possível ler" in error_from(tmp_path)


# Chaves


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ('fim = "2026-01"\n', "", "fim"),
        ("[diesel-gnv]", "[diesel]", "diesel-gnv"),
        ("ufs =", "estado = 1\nufs =", "estado"),
    ],
)
def test_missing_or_unknown_key_in_sources_fails(
    tmp_path: Path, old: str, new: str, key: str
) -> None:
    assert f"fontes.toml: '{key}'" in sources_error(tmp_path, old, new)


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ('valor_minimo = "1.00"\n', "", "limpeza.valor_minimo"),
        ("[limpeza]", '[limpeza]\nvalor_medio = "5.00"', "limpeza.valor_medio"),
        ("[ranking]", "[rankings]", "ranking"),
        ("[limpeza]", "[extra]\n[limpeza]", "extra"),
    ],
)
def test_missing_or_unknown_key_in_parameters_fails(
    tmp_path: Path, old: str, new: str, key: str
) -> None:
    assert f"parametros.toml: '{key}'" in parameters_error(tmp_path, old, new)


def test_section_with_wrong_type_fails(tmp_path: Path) -> None:
    message = parameters_error(tmp_path, "[ranking]\nminimo_postos = 3\n", "")
    assert "'ranking' não foi definido" in message

    parameters = "ranking = 3\n" + change(PARAMETERS, "[ranking]\nminimo_postos = 3\n", "")
    assert "'ranking' precisa ser uma seção" in error_from(
        write_config(tmp_path, parameters=parameters)
    )


# UFs e período


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('["SP", "XX"]', "não existe: XX"),
        ('["sp"]', "não existe: sp"),
        ("[1]", "não existe: 1"),
        ("[]", "pelo menos uma UF"),
        ('"SP"', "pelo menos uma UF"),
        ('["SP", "SP"]', "repetida"),
    ],
)
def test_invalid_ufs_fail(tmp_path: Path, value: str, expected: str) -> None:
    message = sources_error(tmp_path, '["SP", "RJ"]', value)
    assert "fontes.toml: 'ufs'" in message
    assert expected in message


@pytest.mark.parametrize("value", ['"2025-13"', '"2025-00"', '"2025-1"', '"12/2025"', "202512"])
def test_invalid_period_month_fails(tmp_path: Path, value: str) -> None:
    message = sources_error(tmp_path, 'inicio = "2025-12"', f"inicio = {value}")
    assert "fontes.toml: 'inicio' precisa ser" in message


def test_invalid_month_in_group_fails(tmp_path: Path) -> None:
    message = sources_error(tmp_path, '"2026-01" = "ge-01"', '"2026-13" = "ge-01"')
    assert "'gasolina-etanol.2026-13' não é um mês válido" in message


def test_start_after_end_fails(tmp_path: Path) -> None:
    message = sources_error(tmp_path, 'inicio = "2025-12"', 'inicio = "2026-02"')
    assert "'inicio' (2026-02) não pode ser depois de 'fim' (2026-01)" in message


def test_period_with_a_single_month_is_valid(tmp_path: Path) -> None:
    sources = change(SOURCES, 'inicio = "2025-12"', 'inicio = "2026-01"')
    sources = change(sources, '"2025-12" = "ge-12.csv"\n', "")
    sources = change(sources, '"2025-12" = "dg-12.csv"\n', "")

    assert len(load_config(write_config(tmp_path, sources=sources)).sources.files) == 2


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('"2026-01" = "ge-01"\n', "2026-01 em gasolina-etanol"),
        ('"2025-12" = "dg-12.csv"\n', "2025-12 em diesel-gnv"),
    ],
)
def test_missing_month_error_names_month_and_group(
    tmp_path: Path, line: str, expected: str
) -> None:
    message = sources_error(tmp_path, line, "")
    assert message == f"fontes.toml: faltam meses do período: {expected}."


def test_all_missing_months_are_listed(tmp_path: Path) -> None:
    sources = change(SOURCES, '"2026-01" = "ge-01"\n', "")
    sources = change(sources, '"2025-12" = "dg-12.csv"\n', "")

    message = error_from(write_config(tmp_path, sources=sources))
    assert "2026-01 em gasolina-etanol, 2025-12 em diesel-gnv" in message


def test_month_outside_period_fails(tmp_path: Path) -> None:
    line = '"2026-01" = "ge-01"\n'
    message = sources_error(tmp_path, line, line + '"2026-02" = "ge-02.csv"\n')
    assert "fora do período" in message
    assert "2026-02 em gasolina-etanol" in message


# URLs


@pytest.mark.parametrize(
    "url_base",
    [
        "http://www.gov.br/teste/",
        "https://exemplo.com/",
        "https://gov.br/teste/",
        "https://www.gov.br.exemplo.com/",
        "https://www.gov.br@exemplo.com/",
        "https://[www.gov.br/",
        "www.gov.br/teste/",
    ],
)
def test_url_outside_allowed_domain_fails(tmp_path: Path, url_base: str) -> None:
    message = sources_error(tmp_path, "https://www.gov.br/teste/", url_base)
    assert "fontes.toml: 'url_base' precisa ser um URL https do domínio www.gov.br" in message


@pytest.mark.parametrize("suffix", [".exemplo.com/a.csv", "@exemplo.com/a.csv"])
def test_domain_is_checked_after_joining_the_url(tmp_path: Path, suffix: str) -> None:
    sources = change(SOURCES, "https://www.gov.br/teste/", "https://www.gov.br")
    sources = change(sources, "ge-12.csv", suffix)

    message = error_from(write_config(tmp_path, sources=sources))
    assert "'gasolina-etanol.2025-12' precisa ser um URL https" in message


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", "não vazio"), ("ge-12.csv ", "espaço"), ("ge 12.csv", "espaço")],
)
def test_empty_or_spaced_url_fails(tmp_path: Path, value: str, expected: str) -> None:
    message = sources_error(tmp_path, "ge-12.csv", value)
    assert "'gasolina-etanol.2025-12'" in message
    assert expected in message


def test_repeated_url_fails(tmp_path: Path) -> None:
    message = sources_error(tmp_path, "dg-01.csv", "ge-12.csv")
    assert "'diesel-gnv.2026-01' repete o URL de 'gasolina-etanol.2025-12'" in message


# Parâmetros


def test_unquoted_decimal_equals_quoted_one(tmp_path: Path) -> None:
    quoted = load_config(write_config(tmp_path)).parameters
    unquoted_text = PARAMETERS.replace('"', "")
    unquoted = load_config(write_config(tmp_path, parameters=unquoted_text)).parameters

    assert unquoted == quoted
    assert isinstance(unquoted.ethanol_worth_limit, Decimal)
    assert str(unquoted.ethanol_worth_limit) == "0.70"


@pytest.mark.parametrize("value", ['"1,00"', '"abc"', '""', '"NaN"', "nan", "inf", "true", "[1]"])
def test_invalid_decimal_fails(tmp_path: Path, value: str) -> None:
    message = parameters_error(tmp_path, 'valor_minimo = "1.00"', f"valor_minimo = {value}")
    assert "parametros.toml: 'limpeza.valor_minimo'" in message
    assert 'como "1.00"' in message


@pytest.mark.parametrize("value", ["0", "-1.00"])
def test_price_limit_must_be_positive(tmp_path: Path, value: str) -> None:
    message = parameters_error(tmp_path, 'valor_minimo = "1.00"', f'valor_minimo = "{value}"')
    assert "'limpeza.valor_minimo' precisa ser maior que zero" in message


@pytest.mark.parametrize(
    ("line", "example"),
    [
        ('limite_compensa = "0.70"', "0.70"),
        ('limite_depende = "0.75"', "0.75"),
        ('diferenca_muito_acima = "0.05"', "0.05"),
    ],
)
@pytest.mark.parametrize("value", ["70", "5", "1.01", "0", "-0.05"])
def test_fraction_out_of_range_shows_expected_format(
    tmp_path: Path, line: str, example: str, value: str
) -> None:
    key = line.split(" = ")[0]
    message = parameters_error(tmp_path, line, f'{key} = "{value}"')
    assert f"{key}' precisa ser uma fração" in message
    assert f'como "{example}"' in message


def test_fraction_equal_to_one(tmp_path: Path) -> None:
    text = change(PARAMETERS, 'limite_depende = "0.75"', 'limite_depende = "1"')
    assert (
        load_config(write_config(tmp_path, parameters=text)).parameters.ethanol_depends_limit == 1
    )

    message = parameters_error(
        tmp_path, 'diferenca_muito_acima = "0.05"', 'diferenca_muito_acima = "1"'
    )
    assert "menor que 1" in message


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ('valor_maximo = "20.00"', 'valor_maximo = "1.00"', "limpeza.valor_minimo"),
        ('valor_maximo = "20.00"', 'valor_maximo = "0.50"', "limpeza.valor_minimo"),
        ('limite_depende = "0.75"', 'limite_depende = "0.70"', "etanol.limite_compensa"),
        ('limite_depende = "0.75"', 'limite_depende = "0.60"', "etanol.limite_compensa"),
    ],
)
def test_limits_must_be_increasing(tmp_path: Path, old: str, new: str, key: str) -> None:
    assert f"'{key}' precisa ser menor que" in parameters_error(tmp_path, old, new)


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("minimo_postos = 3", "ranking.minimo_postos"),
        ("minimo_postos = 4", "etanol.minimo_postos"),
        ("minimo_postos = 5", "postos.minimo_postos"),
    ],
)
@pytest.mark.parametrize("value", ["0", "-1", "true", "2.5", '"3"'])
def test_minimum_stations_must_be_a_positive_integer(
    tmp_path: Path, line: str, key: str, value: str
) -> None:
    message = parameters_error(tmp_path, line, f"minimo_postos = {value}")
    assert f"parametros.toml: '{key}' precisa ser um número inteiro maior que zero" in message
