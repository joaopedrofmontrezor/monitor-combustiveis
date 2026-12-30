import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from monitor import load
from monitor.config import SourceFile
from monitor.load import COLUMNS, LoadError, LoadSummary, load_files

FIXTURE = Path(__file__).parent / "fixtures" / "coletas.csv"
BOM = b"\xef\xbb\xbf"
HEADER = ";".join(COLUMNS)


def row(name: str = "POSTO", uf: str = "SP", complement: str = "", brand: str = "BRANCA") -> str:
    return (
        f"SE;{uf};CIDADE;{name};00.000.000/0001-01;RUA;1;{complement};BAIRRO;00000-001;"
        f"ETANOL;05/01/2026;4,22;;R$ / litro;{brand}"
    )


def csv_bytes(*rows: str, header: str = HEADER) -> bytes:
    return BOM + "".join(f"{line}\r\n" for line in (header, *rows)).encode()


class Workspace:
    """Pasta raw e banco temporários."""

    def __init__(self, root: Path) -> None:
        self.raw_dir = root / "raw"
        self.raw_dir.mkdir()
        self.db_path = root / "db" / "teste.duckdb"

    def add(self, name: str, content: bytes) -> SourceFile:
        (self.raw_dir / name).write_bytes(content)
        return SourceFile("2026-01", "gasolina-etanol", "https://exemplo.invalid", name)

    def load(self, *files: SourceFile, ufs: tuple[str, ...] = ("SP",)) -> LoadSummary:
        return load_files(files, ufs, self.raw_dir, self.db_path)

    def query(self, sql: str) -> list[tuple]:
        with duckdb.connect(self.db_path, read_only=True) as connection:
            return connection.execute(sql).fetchall()

    def stations(self) -> list[tuple]:
        return self.query(
            "SELECT arquivo_origem, revenda, linha FROM raw.coletas ORDER BY arquivo_origem, linha"
        )


@pytest.fixture
def work(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def test_fixture_is_loaded_as_it_came(work: Workspace) -> None:
    content = FIXTURE.read_bytes()
    assert content.startswith(BOM)
    assert content.count(b"\r\n") == content.count(b"\n") == 6

    assert work.load(work.add("a.csv", content)) == LoadSummary(files=1, read=5, loaded=3)

    loaded = work.query("SELECT * FROM raw.coletas ORDER BY linha")
    # O 1º registro é do RJ e o 4º do PR: a posição é contada antes do filtro de UF.
    assert [line[-1] for line in loaded] == [2, 3, 5]
    assert loaded[0] == (
        "SE",
        "SP",
        "CIDADE FICTICIA",
        "POSTO FICTICIO B LTDA",
        " 00.000.000/0002-02",
        "AVENIDA  IMAGINARIA",
        "SN",
        "LOTE 1; QD A",
        "BAIRRO TESTE",
        "00000-002",
        "ETANOL",
        "06/01/2026",
        "4,22",
        None,
        "R$ / litro",
        "BANDEIRA X",
        "a.csv",
        2,
    )
    assert loaded[1][1:3] == (" sp ", "SÃO FICTÍCIO")


def test_table_has_the_expected_columns(work: Workspace) -> None:
    work.load(work.add("a.csv", csv_bytes(row())))

    columns = work.query(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'raw' ORDER BY ordinal_position"
    )
    expected = [(name, "VARCHAR") for name in (*COLUMNS.values(), "arquivo_origem")]
    assert columns == [*expected, ("linha", "BIGINT")]


def test_loading_twice_does_not_duplicate(work: Workspace) -> None:
    files = [work.add("a.csv", csv_bytes(row("A"))), work.add("b.csv", csv_bytes(row("B")))]

    assert work.load(*files) == work.load(*files) == LoadSummary(files=2, read=2, loaded=2)
    assert work.stations() == [("a.csv", "A", 1), ("b.csv", "B", 1)]


def test_reload_mirrors_files_and_configuration(work: Workspace) -> None:
    first = work.add("a.csv", csv_bytes(row("A"), row("B", uf="RJ")))
    second = work.add("b.csv", csv_bytes(row("C")))
    work.load(first, second, ufs=("SP", "RJ"))
    assert len(work.stations()) == 3

    work.add("a.csv", csv_bytes(row("NOVO"), row("B", uf="RJ")))
    work.load(first)
    assert work.stations() == [("a.csv", "NOVO", 1)]


def test_line_follows_file_order_in_a_large_file(work: Workspace) -> None:
    # Com quase 30 MB, o arquivo é grande o bastante para o DuckDB poder dividi-lo entre threads.
    total = 60_000
    filler = "X" * 400
    rows = (row(str(i), "SP" if i % 3 else "RJ", filler) for i in range(1, total + 1))
    file = work.add("grande.csv", csv_bytes(*rows))
    assert (work.raw_dir / file.filename).stat().st_size > 25_000_000

    assert work.load(file) == LoadSummary(files=1, read=total, loaded=total * 2 // 3)
    assert work.query("SELECT count(*) FROM raw.coletas WHERE linha <> revenda::BIGINT") == [(0,)]


@pytest.mark.parametrize(
    ("header", "problem"),
    [
        (HEADER.replace("Municipio", "Cidade"), "'Cidade' na coluna 3, onde deveria"),
        (HEADER.replace("Revenda;CNPJ da Revenda", "CNPJ da Revenda;Revenda"), "na coluna 4"),
        (HEADER.removesuffix(";Bandeira"), "não tem a coluna 16, 'Bandeira'"),
        (f"{HEADER};Extra", "coluna a mais, a 17: 'Extra'"),
        ("", "coluna 1, 'Regiao - Sigla'"),
    ],
)
def test_wrong_header_cites_file_and_column(work: Workspace, header: str, problem: str) -> None:
    good = work.add("a.csv", csv_bytes(row("A")))
    work.load(good)
    before = work.db_path.read_bytes()

    with pytest.raises(LoadError) as error:
        work.load(good, work.add("b.csv", csv_bytes(row(), header=header)))

    assert "b.csv" in str(error.value)
    assert problem in str(error.value)
    assert work.db_path.read_bytes() == before


OPEN_QUOTE = row(complement='"ABERTA')


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("SE;SP;CIDADE", id="colunas a menos"),
        pytest.param("SE;RJ;CIDADE", id="colunas a menos em outra UF"),
        pytest.param(f"{row()};EXTRA", id="coluna a mais"),
        pytest.param(f"{row(uf='RJ')};", id="coluna a mais vazia"),
        pytest.param(row(complement="LOTE 1; QD A", brand=""), id="separador sem aspas"),
        pytest.param(row(complement='"LOTE" 1'), id="texto depois das aspas"),
        # Com parallel=false, o DuckDB 2.0.1 descarta em silêncio o resto deste arquivo.
        pytest.param(OPEN_QUOTE, id="aspa não fechada"),
        pytest.param(f"{OPEN_QUOTE}\r\n{row(complement='X"')}", id="aspa que junta duas linhas"),
    ],
)
def test_malformed_line_cites_file_and_line(work: Workspace, bad: str) -> None:
    file = work.add("a.csv", csv_bytes(row(), row(), bad, row()))

    with pytest.raises(LoadError, match=r"^a\.csv: a linha 4 do arquivo está malformada"):
        work.load(file)


def test_open_quote_on_last_line_is_an_error(work: Workspace) -> None:
    with pytest.raises(LoadError, match=r"^a\.csv: a linha 3 "):
        work.load(work.add("a.csv", csv_bytes(row(), OPEN_QUOTE)))


def test_empty_last_column_is_accepted(work: Workspace) -> None:
    work.load(work.add("a.csv", csv_bytes(row(brand=""))))
    assert work.query("SELECT bandeira FROM raw.coletas") == [(None,)]


@pytest.mark.parametrize(
    ("uf", "problem"),
    [("", "vazia"), ("  ", "vazia"), ("XX", "desconhecida: 'XX'"), ("SPX", "desconhecida: 'SPX'")],
)
def test_unknown_uf_cites_file_and_line(work: Workspace, uf: str, problem: str) -> None:
    file = work.add("a.csv", csv_bytes(row(), row(uf="RJ"), row(uf=uf)))

    with pytest.raises(LoadError) as error:
        work.load(file)
    assert str(error.value) == f"a.csv: a linha 4 do arquivo tem UF {problem}."


@pytest.mark.parametrize("position", ["cabeçalho", "fim"])
def test_file_that_is_not_utf8_is_an_error(work: Workspace, position: str) -> None:
    accent = "AÇÃO".encode("latin-1")
    start = accent if position == "cabeçalho" else b""
    content = start + csv_bytes(*[row()] * 500) + accent

    with pytest.raises(LoadError, match=r"^a\.csv: o arquivo não está em UTF-8\.$"):
        work.load(work.add("a.csv", content))


def test_missing_files_are_listed_with_the_command(work: Workspace) -> None:
    good = work.add("a.csv", csv_bytes(row()))
    absent = [SourceFile("2026-01", "diesel-gnv", "", name) for name in ("b.csv", "c.csv")]

    with pytest.raises(LoadError, match=r"b\.csv, c\.csv\.\nBaixe com: uv run monitor download"):
        work.load(good, *absent)
    assert not work.db_path.exists()


def test_failure_in_the_last_file_keeps_the_previous_load(work: Workspace) -> None:
    files = [work.add(name, csv_bytes(row(name))) for name in ("a.csv", "b.csv", "c.csv")]
    work.load(*files)
    before = work.stations()

    work.add("a.csv", csv_bytes(row("NOVO"), row("NOVO")))
    work.add("c.csv", csv_bytes(row(), "SE;SP;CIDADE"))
    with pytest.raises(LoadError, match=r"^c\.csv"):
        work.load(*files)

    assert work.stations() == before


def test_interruption_during_a_query_keeps_the_previous_load(
    work: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = work.add("a.csv", csv_bytes(row("A")))
    work.load(file)

    def interrupted(*args: object) -> None:
        raise RuntimeError("Query interrupted")

    monkeypatch.setattr(load, "_load_file", interrupted)
    with pytest.raises(KeyboardInterrupt):
        work.load(file)
    assert work.stations() == [("a.csv", "A", 1)]


def test_uf_without_lines_only_warns(work: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    files = [
        work.add("a.csv", csv_bytes(row(), row(uf=" rj "))),
        work.add("b.csv", csv_bytes(row())),
    ]

    assert work.load(*files, ufs=("SP", "RJ")).loaded == 3
    captured = capsys.readouterr()
    assert captured.err == "  Aviso: b.csv não tem linhas de RJ.\n"
    assert captured.out == (
        "[1/2] a.csv: 2 lidas, 2 carregadas\n[2/2] b.csv: 1 lidas, 1 carregadas\n"
    )


def test_file_with_only_the_header_warns(
    work: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert work.load(work.add("a.csv", csv_bytes())) == LoadSummary(files=1, read=0, loaded=0)
    assert "Aviso: a.csv não tem linhas de SP" in capsys.readouterr().err


def test_database_open_in_another_program(work: Workspace) -> None:
    file = work.add("a.csv", csv_bytes(row()))
    work.load(file)
    code = (
        "import duckdb, sys; connection = duckdb.connect(sys.argv[1]); "
        "print('aberto', flush=True); sys.stdin.read()"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, str(work.db_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as other:
        assert other.stdout.readline().strip() == "aberto"
        with pytest.raises(LoadError, match="o banco está aberto em outro programa"):
            work.load(file)
        other.communicate("")

    assert work.load(file).loaded == 1


def test_invalid_database_file(work: Workspace) -> None:
    work.db_path.parent.mkdir()
    work.db_path.write_bytes(b"nao e um banco" * 1000)

    with pytest.raises(LoadError, match=r"^teste\.duckdb: não foi possível abrir o banco"):
        work.load(work.add("a.csv", csv_bytes(row())))
