"""Acesso ao banco DuckDB, comum às etapas que gravam nele."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import duckdb

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "db" / "monitor.duckdb"


@contextmanager
def transaction(db_path: Path, error_type: type[Exception]) -> Iterator[duckdb.DuckDBPyConnection]:
    """Abre o banco e grava tudo no final. Em erro ou Ctrl+C, nada muda.

    As falhas do DuckDB viram `error_type`, com a mensagem pronta para o usuário.
    """
    # Fechar a conexão sem COMMIT desfaz a transação, inclusive em erro e Ctrl+C.
    with closing(_connect(db_path, error_type)) as connection:
        try:
            connection.execute("BEGIN")
            yield connection
            connection.execute("COMMIT")
        except RuntimeError as error:
            # É assim que o DuckDB entrega um Ctrl+C no meio de uma consulta.
            if str(error) == "Query interrupted":
                raise KeyboardInterrupt from error
            raise
        except duckdb.Error as error:
            raise error_type(
                f"{db_path.name}: falha ao gravar ({type(error).__name__})."
            ) from error


def _connect(db_path: Path, error_type: type[Exception]) -> duckdb.DuckDBPyConnection:
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # É o padrão. Fica explícito porque a ordem do read_csv, usada em `linha`, depende dele.
        return duckdb.connect(db_path, config={"preserve_insertion_order": True})
    except (duckdb.Error, OSError) as error:
        message = str(error)
        # O primeiro texto vem no Windows, o segundo no Linux e no macOS.
        if "already open" in message or "Could not set lock" in message:
            raise error_type(
                f"{db_path.name}: o banco está aberto em outro programa. "
                "Feche-o e rode o comando de novo."
            ) from error
        raise error_type(
            f"{db_path.name}: não foi possível abrir o banco ({type(error).__name__})."
        ) from error
