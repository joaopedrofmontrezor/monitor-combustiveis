"""Carga dos CSVs de `data/raw/` na tabela `raw.coletas`, sem interpretar os valores."""

import csv
import re
import sys
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

import duckdb

from monitor.config import UFS, SourceFile

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "db" / "monitor.duckdb"

# Cabeçalho da ANP, na ordem do arquivo, e o nome da coluna no banco.
COLUMNS = {
    "Regiao - Sigla": "regiao_sigla",
    "Estado - Sigla": "estado_sigla",
    "Municipio": "municipio",
    "Revenda": "revenda",
    "CNPJ da Revenda": "cnpj_da_revenda",
    "Nome da Rua": "nome_da_rua",
    "Numero Rua": "numero_rua",
    "Complemento": "complemento",
    "Bairro": "bairro",
    "Cep": "cep",
    "Produto": "produto",
    "Data da Coleta": "data_da_coleta",
    "Valor de Venda": "valor_de_venda",
    "Valor de Compra": "valor_de_compra",
    "Unidade de Medida": "unidade_de_medida",
    "Bandeira": "bandeira",
}
DELIMITER = ";"

# Os nomes de colunas abaixo são as constantes acima. Caminhos e UFs entram como parâmetro.
_NAMES = ", ".join(COLUMNS.values())

_CREATE_TABLE = f"""
CREATE OR REPLACE TABLE raw.coletas (
    {", ".join(f"{name} VARCHAR" for name in COLUMNS.values())},
    arquivo_origem VARCHAR NOT NULL,
    linha BIGINT NOT NULL
)
"""

# A posição é calculada aqui, com o arquivo inteiro, antes do filtro de UF. O DuckDB garante a
# ordem do arquivo no read_csv e em janelas com OVER () vazio.
#
# As três opções de tolerância ficam escritas, mesmo iguais ao padrão, porque com qualquer
# uma delas trocada uma linha malformada seria pulada ou completada em silêncio.
# Não use parallel=false: no DuckDB 2.0.1, uma aspa não fechada descarta o resto sem erro.
_READ_FILE = f"""
CREATE OR REPLACE TEMP TABLE leitura AS
SELECT row_number() OVER () AS linha, {_NAMES}
FROM read_csv(
    ?,
    columns = ?,
    auto_detect = false,
    header = true,
    delim = '{DELIMITER}',
    quote = '"',
    escape = '"',
    ignore_errors = false,
    null_padding = false,
    strict_mode = true
)
"""

_FIRST_LINE_BREAK = f"""
SELECT min(linha) FROM leitura WHERE regexp_matches(concat_ws('', {_NAMES}), '[\\r\\n]')
"""

_UF = "upper(trim(estado_sigla))"

_FIRST_UNKNOWN_UF = f"""
SELECT linha, estado_sigla FROM leitura
WHERE {_UF} IS NULL OR NOT list_contains(?, {_UF})
ORDER BY linha LIMIT 1
"""

_INSERT = f"""
INSERT INTO raw.coletas ({_NAMES}, arquivo_origem, linha)
SELECT {_NAMES}, ?, linha FROM leitura WHERE list_contains(?, {_UF})
"""


class LoadError(Exception):
    """Falha que cancela a carga inteira. A mensagem é mostrada ao usuário."""


@dataclass(frozen=True)
class LoadSummary:
    files: int
    read: int
    loaded: int


def load_files(
    files: Sequence[SourceFile], ufs: Sequence[str], raw_dir: Path, db_path: Path
) -> LoadSummary:
    """Refaz `raw.coletas` com os arquivos, em uma transação. Se um falhar, nada muda."""
    _check_files(files, raw_dir)
    read = loaded = 0
    # Fechar a conexão sem COMMIT desfaz a transação, inclusive em erro e Ctrl+C.
    with closing(_connect(db_path)) as connection:
        try:
            connection.execute("BEGIN")
            connection.execute("CREATE SCHEMA IF NOT EXISTS raw")
            connection.execute(_CREATE_TABLE)
            for position, file in enumerate(files, start=1):
                print(f"[{position}/{len(files)}] {file.filename}: ", end="", flush=True)
                file_read, file_loaded, missing = _load_file(connection, raw_dir, file, ufs)
                read += file_read
                loaded += file_loaded
                print(f"{format_count(file_read)} lidas, {format_count(file_loaded)} carregadas")
                if missing:
                    sys.stdout.flush()
                    print(
                        f"  Aviso: {file.filename} não tem linhas de {', '.join(missing)}.",
                        file=sys.stderr,
                    )
            connection.execute("COMMIT")
        except RuntimeError as error:
            # É assim que o DuckDB entrega um Ctrl+C no meio de uma consulta.
            if str(error) == "Query interrupted":
                raise KeyboardInterrupt from error
            raise
        except duckdb.Error as error:
            raise LoadError(f"{db_path.name}: falha ao gravar ({type(error).__name__}).") from error
    return LoadSummary(files=len(files), read=read, loaded=loaded)


def format_count(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _check_files(files: Iterable[SourceFile], raw_dir: Path) -> None:
    """Confere todos os arquivos antes de abrir o banco."""
    paths = [raw_dir / file.filename for file in files]
    missing = [path.name for path in paths if not path.is_file()]
    if missing:
        raise LoadError(
            f"Arquivos não encontrados em {raw_dir}: {', '.join(missing)}.\n"
            "Baixe com: uv run monitor download"
        )
    for path in paths:
        _check_file(path)


def _check_file(path: Path) -> None:
    try:
        # newline="" preserva CR e LF; utf-8-sig aceita o arquivo com ou sem BOM.
        with path.open(encoding="utf-8-sig", newline="") as lines:
            _check_header(path.name, _split(lines.readline()))
            for number, line in enumerate(lines, start=2):
                # O DuckDB aceita um campo a mais quando ele é vazio. Com um ";" sem aspas no
                # endereço e a bandeira vazia, as colunas seriam deslocadas sem erro.
                if line.rstrip("\r\n").endswith(DELIMITER) and len(_split(line)) != len(COLUMNS):
                    raise _malformed(path.name, number)
    except UnicodeDecodeError as error:
        raise LoadError(f"{path.name}: o arquivo não está em UTF-8.") from error
    except (OSError, csv.Error) as error:
        raise LoadError(
            f"{path.name}: não foi possível ler o arquivo ({type(error).__name__})."
        ) from error


def _split(line: str) -> list[str]:
    return next(csv.reader([line], delimiter=DELIMITER), [])


def _check_header(filename: str, header: Sequence[str]) -> None:
    for position, (expected, found) in enumerate(zip_longest(COLUMNS, header), start=1):
        if expected == found:
            continue
        if expected is None:
            problem = f"tem uma coluna a mais, a {position}: '{found}'"
        elif found is None:
            problem = f"não tem a coluna {position}, '{expected}'"
        else:
            problem = f"tem '{found}' na coluna {position}, onde deveria estar '{expected}'"
        raise LoadError(f"{filename}: o cabeçalho {problem}.")


def _connect(db_path: Path) -> duckdb.DuckDBPyConnection:
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # É o padrão. Fica explícito porque a ordem do read_csv, usada em `linha`, depende dele.
        return duckdb.connect(db_path, config={"preserve_insertion_order": True})
    except (duckdb.Error, OSError) as error:
        message = str(error)
        # O primeiro texto vem no Windows, o segundo no Linux e no macOS.
        if "already open" in message or "Could not set lock" in message:
            raise LoadError(
                f"{db_path.name}: o banco está aberto em outro programa. "
                "Feche-o e rode o comando de novo."
            ) from error
        raise LoadError(
            f"{db_path.name}: não foi possível abrir o banco ({type(error).__name__})."
        ) from error


def _load_file(
    connection: duckdb.DuckDBPyConnection, raw_dir: Path, file: SourceFile, ufs: Sequence[str]
) -> tuple[int, int, list[str]]:
    """Devolve as linhas lidas, as carregadas e as UFs configuradas que não apareceram."""
    name = file.filename
    schema = dict.fromkeys(COLUMNS.values(), "VARCHAR")
    try:
        connection.execute(_READ_FILE, [str(raw_dir / name), schema])
    except duckdb.Error as error:
        raise _read_error(name, error) from error

    # Uma aspa aberta por engano pode juntar duas linhas em um registro que parece válido.
    broken = connection.execute(_FIRST_LINE_BREAK).fetchall()[0][0]
    if broken is not None:
        raise _malformed(name, _file_line(broken))
    unknown = connection.execute(_FIRST_UNKNOWN_UF, [list(UFS)]).fetchall()
    if unknown:
        position, uf = unknown[0]
        found = f"desconhecida: '{uf}'" if uf and uf.strip() else "vazia"
        raise LoadError(f"{name}: a linha {_file_line(position)} do arquivo tem UF {found}.")

    read = connection.execute("SELECT count(*) FROM leitura").fetchall()[0][0]
    loaded = connection.execute(_INSERT, [name, list(ufs)]).fetchall()[0][0]
    found_ufs = {
        uf for (uf,) in connection.execute(f"SELECT DISTINCT {_UF} FROM leitura").fetchall()
    }
    return read, loaded, [uf for uf in ufs if uf not in found_ufs]


def _file_line(position: int) -> int:
    """Linha vista em um editor: `linha` conta a partir do primeiro registro, sem o cabeçalho."""
    return position + 1


def _malformed(filename: str, line: int | str) -> LoadError:
    return LoadError(
        f"{filename}: a linha {line} do arquivo está malformada. "
        "Confira as aspas e o número de colunas."
    )


def _read_error(filename: str, error: duckdb.Error) -> LoadError:
    # A mensagem do DuckDB vem em inglês e com a linha original, por isso só o número é usado.
    if line := re.search(r"CSV Error on Line: (\d+)", str(error)):
        return _malformed(filename, line[1])
    return LoadError(f"{filename}: não foi possível ler o arquivo como CSV.")
