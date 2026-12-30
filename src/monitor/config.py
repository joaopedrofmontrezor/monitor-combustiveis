"""Leitura e validação dos arquivos de `config/`."""

import re
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
SOURCES_FILE = "fontes.toml"
PARAMETERS_FILE = "parametros.toml"

GROUPS = ("gasolina-etanol", "diesel-gnv")
ALLOWED_HOST = "www.gov.br"
UFS = tuple(
    "AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split()
)

_MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
_DECIMAL_TEXT = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class ConfigError(Exception):
    """Configuração ausente ou inválida. A mensagem é mostrada ao usuário."""


@dataclass(frozen=True)
class SourceFile:
    """Um arquivo mensal da ANP."""

    month: str
    group: str
    url: str
    filename: str


@dataclass(frozen=True)
class Sources:
    ufs: tuple[str, ...]
    start_month: str
    end_month: str
    files: tuple[SourceFile, ...]


@dataclass(frozen=True)
class Parameters:
    """Limites de negócio. O significado está no SPEC, seções 5 e 7."""

    min_plausible_price: Decimal
    max_plausible_price: Decimal
    ranking_min_stations: int
    ethanol_min_stations: int
    ethanol_worth_limit: Decimal
    ethanol_depends_limit: Decimal
    city_min_stations: int
    far_above_ratio: Decimal


@dataclass(frozen=True)
class Config:
    sources: Sources
    parameters: Parameters


def load_config(config_dir: Path = CONFIG_DIR) -> Config:
    """Lê os dois arquivos de configuração ou levanta `ConfigError`."""
    return Config(
        sources=_load_sources(config_dir / SOURCES_FILE),
        parameters=_load_parameters(config_dir / PARAMETERS_FILE),
    )


def is_allowed_url(url: str) -> bool:
    """Diz se o URL é https no domínio da ANP. Vale também para o fim de um redirecionamento."""
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname == ALLOWED_HOST
    except ValueError:
        return False


class _Table:
    """Tabela do TOML que sabe citar o arquivo e a chave nos erros."""

    def __init__(self, file: str, data: dict[str, Any], name: str = "") -> None:
        self.file = file
        self.data = data
        self.name = name

    def error(self, key: str, message: str) -> ConfigError:
        label = f"{self.name}.{key}" if self.name else key
        return ConfigError(f"{self.file}: '{label}' {message}")

    def require_keys(self, expected: Sequence[str]) -> None:
        for key in expected:
            if key not in self.data:
                raise self.error(key, "não foi definido.")
        for key in self.data:
            if key not in expected:
                raise self.error(key, "não é uma chave conhecida. Confira o nome.")

    def table(self, key: str) -> "_Table":
        value = self.data[key]
        if not isinstance(value, dict):
            raise self.error(key, f"precisa ser uma seção, escrita como [{key}].")
        return _Table(self.file, value, key)

    def text(self, key: str) -> str:
        value = self.data[key]
        if not isinstance(value, str) or not value:
            raise self.error(key, "precisa ser um texto entre aspas, não vazio.")
        return value

    def month(self, key: str) -> str:
        value = self.text(key)
        if not _MONTH.fullmatch(value):
            raise self.error(key, f'precisa ser um mês no formato "AAAA-MM". Veio "{value}".')
        return value

    def minimum(self, key: str) -> int:
        value = self.data[key]
        # bool é subclasse de int: sem esta checagem, true passaria como 1.
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise self.error(key, "precisa ser um número inteiro maior que zero.")
        return value

    def decimal(self, key: str, example: str) -> Decimal:
        value = self.data[key]
        number = None
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int) and not isinstance(value, bool):
            number = Decimal(value)
        elif isinstance(value, str) and _DECIMAL_TEXT.fullmatch(value):
            number = Decimal(value)
        if number is None or not number.is_finite():
            raise self.error(key, f'precisa ser um número com ponto decimal, como "{example}".')
        return number

    def price(self, key: str, example: str) -> Decimal:
        value = self.decimal(key, example)
        if value <= 0:
            raise self.error(key, f"precisa ser maior que zero. Veio {value}.")
        return value

    def fraction(self, key: str, example: str, *, allow_one: bool) -> Decimal:
        value = self.decimal(key, example)
        if value <= 0 or value > 1 or (value == 1 and not allow_one):
            upper = "no máximo 1" if allow_one else "menor que 1"
            raise self.error(
                key,
                f'precisa ser uma fração maior que 0 e {upper}, como "{example}". Veio {value}.',
            )
        return value


def _read_toml(path: Path) -> _Table:
    try:
        # parse_float evita que um decimal sem aspas passe por float.
        data = tomllib.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    except FileNotFoundError as error:
        raise ConfigError(f"{path.name}: arquivo não encontrado em {path.parent}.") from error
    except UnicodeDecodeError as error:
        raise ConfigError(f"{path.name}: o arquivo precisa ser salvo em UTF-8.") from error
    except OSError as error:
        raise ConfigError(f"{path.name}: não foi possível ler o arquivo.") from error
    except tomllib.TOMLDecodeError as error:
        # A mensagem do tomllib vem em inglês, por isso só a posição é repassada.
        position = re.search(r"at line (\d+), column (\d+)", str(error))
        where = f" na linha {position[1]}, coluna {position[2]}" if position else ""
        raise ConfigError(
            f"{path.name}: TOML malformado{where}. Confira aspas, colchetes e chaves repetidas."
        ) from error
    return _Table(path.name, data)


def _load_sources(path: Path) -> Sources:
    root = _read_toml(path)
    root.require_keys(["ufs", "inicio", "fim", "url_base", *GROUPS])
    ufs = _read_ufs(root)
    start, end = root.month("inicio"), root.month("fim")
    if start > end:
        raise root.error("inicio", f"({start}) não pode ser depois de 'fim' ({end}).")
    return Sources(ufs=ufs, start_month=start, end_month=end, files=_read_files(root, start, end))


def _read_ufs(root: _Table) -> tuple[str, ...]:
    ufs = root.data["ufs"]
    if not isinstance(ufs, list) or not ufs:
        raise root.error("ufs", 'precisa ser uma lista com pelo menos uma UF, como ["SP"].')
    for uf in ufs:
        if uf not in UFS:
            raise root.error("ufs", f"tem uma UF que não existe: {uf}. Use a sigla em maiúsculas.")
    if len(set(ufs)) != len(ufs):
        raise root.error("ufs", "tem UF repetida.")
    return tuple(ufs)


def _read_files(root: _Table, start: str, end: str) -> tuple[SourceFile, ...]:
    url_base = root.text("url_base")
    _check_url(root, "url_base", url_base)
    months = tuple(_months_between(start, end))
    groups = [root.table(group) for group in GROUPS]
    _check_months(root, groups, months)

    files: list[SourceFile] = []
    seen: dict[str, str] = {}
    for group in groups:
        for month in months:
            # O trecho do TOML é usado como está: os URLs da ANP não seguem um padrão.
            url = url_base + group.text(month)
            _check_url(group, month, url)
            if url in seen:
                raise group.error(month, f"repete o URL de '{seen[url]}'.")
            seen[url] = f"{group.name}.{month}"
            files.append(SourceFile(month, group.name, url, f"{month}_{group.name}.csv"))
    return tuple(files)


def _check_months(root: _Table, groups: Sequence[_Table], months: Sequence[str]) -> None:
    missing = []
    extra = []
    for group in groups:
        for key in group.data:
            if not _MONTH.fullmatch(key):
                raise group.error(key, 'não é um mês válido no formato "AAAA-MM".')
        missing += [f"{month} em {group.name}" for month in months if month not in group.data]
        extra += [f"{month} em {group.name}" for month in group.data if month not in months]
    if missing:
        raise ConfigError(f"{root.file}: faltam meses do período: {', '.join(missing)}.")
    if extra:
        raise ConfigError(
            f"{root.file}: há meses fora do período de 'inicio' a 'fim': {', '.join(extra)}."
        )


def _months_between(start: str, end: str) -> Iterator[str]:
    year, month = map(int, start.split("-"))
    while (current := f"{year:04}-{month:02}") <= end:
        yield current
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def _check_url(table: _Table, key: str, url: str) -> None:
    if any(char.isspace() for char in url):
        raise table.error(key, "tem espaço ou quebra de linha no URL.")
    if not is_allowed_url(url):
        raise table.error(key, f"precisa ser um URL https do domínio {ALLOWED_HOST}. Veio {url}")


def _load_parameters(path: Path) -> Parameters:
    root = _read_toml(path)
    root.require_keys(["limpeza", "ranking", "etanol", "postos"])
    cleaning, ranking = root.table("limpeza"), root.table("ranking")
    ethanol, stations = root.table("etanol"), root.table("postos")
    cleaning.require_keys(["valor_minimo", "valor_maximo"])
    ranking.require_keys(["minimo_postos"])
    ethanol.require_keys(["minimo_postos", "limite_compensa", "limite_depende"])
    stations.require_keys(["minimo_postos", "diferenca_muito_acima"])

    parameters = Parameters(
        min_plausible_price=cleaning.price("valor_minimo", "1.00"),
        max_plausible_price=cleaning.price("valor_maximo", "20.00"),
        ranking_min_stations=ranking.minimum("minimo_postos"),
        ethanol_min_stations=ethanol.minimum("minimo_postos"),
        ethanol_worth_limit=ethanol.fraction("limite_compensa", "0.70", allow_one=True),
        ethanol_depends_limit=ethanol.fraction("limite_depende", "0.75", allow_one=True),
        city_min_stations=stations.minimum("minimo_postos"),
        far_above_ratio=stations.fraction("diferenca_muito_acima", "0.05", allow_one=False),
    )
    if parameters.min_plausible_price >= parameters.max_plausible_price:
        raise cleaning.error("valor_minimo", "precisa ser menor que 'limpeza.valor_maximo'.")
    if parameters.ethanol_worth_limit >= parameters.ethanol_depends_limit:
        raise ethanol.error("limite_compensa", "precisa ser menor que 'etanol.limite_depende'.")
    return parameters
