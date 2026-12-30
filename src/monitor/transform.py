"""Execução dos arquivos de `sql/`, em ordem de nome, com os limites da configuração."""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path

import duckdb

from monitor.config import Parameters
from monitor.database import transaction

SQL_DIR = Path(__file__).resolve().parents[2] / "sql"

type SqlValue = Decimal | int

_HAS_RAW = """
SELECT count(*) FROM information_schema.tables
WHERE table_schema = 'raw' AND table_name = 'coletas'
"""


class TransformError(Exception):
    """Falha que cancela a transformação inteira. A mensagem é mostrada ao usuário."""


def run_sql_files(parameters: Parameters, sql_dir: Path, db_path: Path) -> None:
    """Roda todos os SQLs em uma transação. Se um falhar, nada muda no banco."""
    # Sem esta checagem, a conexão criaria um banco vazio.
    if not db_path.is_file():
        raise _missing_load(f"{db_path.name}: o banco ainda não existe.")
    with transaction(db_path, TransformError) as connection:
        if connection.execute(_HAS_RAW).fetchall() == [(0,)]:
            raise _missing_load(f"{db_path.name}: a tabela raw.coletas não existe.")
        run_scripts(connection, parameters, sql_dir)


def run_scripts(
    connection: duckdb.DuckDBPyConnection, parameters: Parameters, sql_dir: Path
) -> None:
    """Roda os SQLs em ordem de nome. A transação fica por conta de quem chama."""
    scripts = _read_scripts(sql_dir)
    values = sql_parameters(parameters)
    for position, (name, sql) in enumerate(scripts, start=1):
        print(f"[{position}/{len(scripts)}] {name}", flush=True)
        _run_script(connection, name, sql, values)


def sql_parameters(parameters: Parameters) -> dict[str, SqlValue]:
    """Nomes usados nos SQLs: a seção e a chave de `parametros.toml`."""
    return {
        "limpeza_valor_minimo": parameters.min_plausible_price,
        "limpeza_valor_maximo": parameters.max_plausible_price,
        "ranking_minimo_postos": parameters.ranking_min_stations,
        "etanol_minimo_postos": parameters.ethanol_min_stations,
        "etanol_limite_compensa": parameters.ethanol_worth_limit,
        "etanol_limite_depende": parameters.ethanol_depends_limit,
        "postos_minimo_postos": parameters.city_min_stations,
        "postos_diferenca_muito_acima": parameters.far_above_ratio,
    }


def _missing_load(problem: str) -> TransformError:
    return TransformError(f"{problem}\nCarregue os dados com: uv run monitor load")


def _read_scripts(sql_dir: Path) -> Sequence[tuple[str, str]]:
    # A ordem usa o texto do nome: a de Path muda entre Windows e Linux.
    paths = sorted(sql_dir.glob("*.sql"), key=lambda path: path.name)
    if not paths:
        raise TransformError(f"Nenhum arquivo .sql encontrado em {sql_dir}.")
    scripts = []
    for path in paths:
        try:
            scripts.append((path.name, path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as error:
            raise TransformError(
                f"{path.name}: não foi possível ler o arquivo ({type(error).__name__})."
            ) from error
    return scripts


def _run_script(
    connection: duckdb.DuckDBPyConnection, name: str, sql: str, values: Mapping[str, SqlValue]
) -> None:
    try:
        statements = connection.extract_statements(sql)
    except duckdb.Error as error:
        raise _sql_error(f"{name}: SQL malformado", error) from error
    for number, statement in enumerate(statements, start=1):
        # O DuckDB recusa parâmetro que a instrução não usa, por isso cada uma recebe só os seus.
        used = sorted(statement.named_parameters)
        unknown = [parameter for parameter in used if parameter not in values]
        if unknown:
            raise TransformError(
                f"{name}: a instrução {number} usa parâmetro que não existe: "
                f"{', '.join(f'${parameter}' for parameter in unknown)}."
            )
        try:
            connection.execute(statement, {parameter: values[parameter] for parameter in used})
        except duckdb.Error as error:
            raise _sql_error(f"{name}: falha na instrução {number}", error) from error


def _sql_error(problem: str, error: duckdb.Error) -> TransformError:
    # Aqui o texto do DuckDB, em inglês, é repassado: sem ele não dá para corrigir o SQL.
    return TransformError(f"{problem} ({type(error).__name__}).\nMensagem do DuckDB: {error}")
