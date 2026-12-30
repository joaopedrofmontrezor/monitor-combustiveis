import errno
import os
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest

from monitor import download
from monitor.config import SourceFile, is_allowed_url
from monitor.download import DownloadSummary, download_files

HEADER = "Regiao - Sigla;Estado - Sigla;Municipio\r\n"
CSV = b"\xef\xbb\xbf" + f"{HEADER}SE;SP;CIDADE FICTICIA\r\n".encode()
OLD = b"conteudo antigo"


@dataclass
class Reply:
    status: int = 200
    body: bytes = CSV
    # "auto" envia o tamanho real, None omite o cabeçalho e um número envia esse valor.
    length: int | str | None = "auto"
    location: str | None = None
    hang: bool = False


@dataclass
class Server:
    """Servidor local. Cada caminho responde a sua lista em ordem e repete a última resposta."""

    base: str
    replies: dict[str, list[Reply]] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    user_agents: list[str | None] = field(default_factory=list)
    release: threading.Event = field(default_factory=threading.Event)

    def add(self, name: str, *replies: Reply) -> SourceFile:
        self.replies[f"/{name}"] = list(replies)
        return SourceFile("2026-01", "gasolina-etanol", f"{self.base}/{name}", f"{name}.csv")


@pytest.fixture
def server() -> Iterator[Server]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests.append(self.path)
            state.user_agents.append(self.headers["User-Agent"])
            queue = state.replies[self.path]
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if reply.hang:
                state.release.wait(10)
                return
            self.send_response(reply.status)
            if reply.location:
                self.send_header("Location", reply.location)
            if reply.length is not None:
                length = len(reply.body) if reply.length == "auto" else reply.length
                self.send_header("Content-Length", str(length))
            self.end_headers()
            self.wfile.write(reply.body)

        def log_message(self, *args: Any) -> None:
            pass

    http_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state = Server(base=f"http://127.0.0.1:{http_server.server_port}")
    thread = threading.Thread(target=http_server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield state
    state.release.set()
    http_server.shutdown()
    thread.join()
    http_server.server_close()


@pytest.fixture
def waits() -> list[float]:
    return []


@pytest.fixture
def run(server: Server, tmp_path: Path, waits: list[float]):
    """Baixa para `tmp_path`, aceitando o servidor local e sem esperar de verdade."""

    def _run(*files: SourceFile, **options: Any) -> DownloadSummary:
        options.setdefault("is_allowed", lambda url: url.startswith(f"{server.base}/"))
        options.setdefault("sleep", waits.append)
        return download_files(files, tmp_path, **options)

    return _run


def names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def test_downloads_file_and_identifies_itself(run, server: Server, tmp_path: Path) -> None:
    summary = run(server.add("a", Reply()))

    assert summary == DownloadSummary(downloaded=["a.csv"])
    assert (tmp_path / "a.csv").read_bytes() == CSV
    assert names(tmp_path) == ["a.csv"]
    assert server.user_agents == [f"monitor-combustiveis/{version('monitor-combustiveis')}"]


def test_creates_the_folder(server: Server, tmp_path: Path) -> None:
    folder = tmp_path / "data" / "raw"
    download_files([server.add("a", Reply())], folder, is_allowed=lambda url: True)
    assert names(folder) == ["a.csv"]


def test_second_run_downloads_nothing(run, server: Server) -> None:
    files = [server.add("a", Reply()), server.add("b", Reply())]
    run(*files)
    server.requests.clear()

    assert run(*files) == DownloadSummary(skipped=["a.csv", "b.csv"])
    assert server.requests == []


def test_force_replaces_existing_file(run, server: Server, tmp_path: Path) -> None:
    (tmp_path / "a.csv").write_bytes(OLD)
    assert run(server.add("a", Reply()), force=True).downloaded == ["a.csv"]
    assert (tmp_path / "a.csv").read_bytes() == CSV


def test_failed_force_keeps_the_old_file(run, server: Server, tmp_path: Path) -> None:
    (tmp_path / "a.csv").write_bytes(OLD)
    assert "a.csv" in run(server.add("a", Reply(status=404)), force=True).failed
    assert (tmp_path / "a.csv").read_bytes() == OLD


def test_one_failure_does_not_stop_the_others(run, server: Server, tmp_path: Path) -> None:
    summary = run(
        server.add("a", Reply()), server.add("b", Reply(status=404)), server.add("c", Reply())
    )
    assert summary.downloaded == ["a.csv", "c.csv"]
    assert summary.failed == {"b.csv": "o servidor respondeu HTTP 404"}
    assert names(tmp_path) == ["a.csv", "c.csv"]


def test_url_with_accent_fails_only_for_that_file(run, server: Server) -> None:
    summary = run(server.add("preço", Reply()), server.add("b", Reply()))
    assert "acento" in summary.failed["preço.csv"]
    assert summary.downloaded == ["b.csv"]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_status_is_retried(run, server: Server, waits: list[float], status: int) -> None:
    file = server.add("a", Reply(status=status), Reply(status=status), Reply())
    assert run(file).downloaded == ["a.csv"]
    assert waits == [2, 4]


def test_gives_up_after_three_attempts(run, server: Server, waits: list[float]) -> None:
    assert "HTTP 503" in run(server.add("a", Reply(status=503))).failed["a.csv"]
    assert len(server.requests) == 3
    assert waits == [2, 4]


@pytest.mark.parametrize("status", [403, 404, 410])
def test_permanent_status_is_not_retried(run, server: Server, status: int) -> None:
    assert f"HTTP {status}" in run(server.add("a", Reply(status=status))).failed["a.csv"]
    assert len(server.requests) == 1


def test_truncated_file_is_retried_and_leaves_nothing(run, server: Server, tmp_path: Path) -> None:
    summary = run(server.add("a", Reply(length=len(CSV) + 100)))
    assert "arquivo incompleto" in summary.failed["a.csv"]
    assert len(server.requests) == 3
    assert names(tmp_path) == []


def test_timeout_is_retried(run, server: Server) -> None:
    summary = run(server.add("a", Reply(hang=True), Reply()), timeout=0.3)
    assert summary.downloaded == ["a.csv"]
    assert len(server.requests) == 2


def test_file_without_content_length_is_accepted(run, server: Server, tmp_path: Path) -> None:
    assert run(server.add("a", Reply(length=None))).downloaded == ["a.csv"]
    assert (tmp_path / "a.csv").read_bytes() == CSV


def test_header_without_bom_is_accepted(run, server: Server) -> None:
    assert run(server.add("a", Reply(body=HEADER.encode()))).downloaded == ["a.csv"]


@pytest.mark.parametrize(
    "body",
    [b"<!DOCTYPE html><html></html>", b"", b"Regiao - Sigla", b"Regiao;Estado;Municipio\r\n"],
    ids=["html", "vazio", "cortado", "outro-cabecalho"],
)
@pytest.mark.parametrize("length", ["auto", None], ids=["com-tamanho", "sem-tamanho"])
def test_unexpected_content_is_refused_at_once(
    run, server: Server, tmp_path: Path, body: bytes, length: str | None
) -> None:
    summary = run(server.add("a", Reply(body=body, length=length)))
    assert "não é o CSV esperado" in summary.failed["a.csv"]
    assert len(server.requests) == 1
    assert names(tmp_path) == []


def test_allowed_redirect_is_followed(run, server: Server) -> None:
    target = server.add("b", Reply())
    assert run(server.add("a", Reply(status=302, location=target.url))).downloaded == ["a.csv"]


def test_redirect_to_refused_address_fails_at_once(run, server: Server, tmp_path: Path) -> None:
    outside = server.add("fora", Reply())
    file = server.add("a", Reply(status=302, location=outside.url))
    summary = run(file, is_allowed=lambda url: not url.endswith("/fora"))
    assert "endereço não permitido" in summary.failed["a.csv"]
    assert server.requests == ["/a", "/fora"]
    assert names(tmp_path) == []


def test_default_rule_refuses_the_local_server(server: Server, tmp_path: Path) -> None:
    summary = download_files([server.add("a", Reply())], tmp_path)
    assert "endereço não permitido" in summary.failed["a.csv"]


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://www.gov.br/anp/a.csv", True),
        ("http://www.gov.br/anp/a.csv", False),
        ("https://gov.br/anp/a.csv", False),
        ("https://www.gov.br.exemplo.com/a.csv", False),
        ("https://localhost/a.csv", False),
        ("https://[invalido/a.csv", False),
    ],
)
def test_production_rule_checks_scheme_and_host(url: str, allowed: bool) -> None:
    assert is_allowed_url(url) is allowed


def test_invalid_certificate_is_not_retried(
    run, server: Server, waits: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def refuse(request: urllib.request.Request, timeout: float) -> None:
        calls.append(request.full_url)
        raise urllib.error.URLError(ssl.SSLCertVerificationError("certificado de teste"))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    assert "certificado TLS" in run(server.add("a", Reply())).failed["a.csv"]
    assert len(calls) == 1
    assert waits == []


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PermissionError(errno.EACCES, "travado"), "Excel"),
        (OSError(errno.ENOSPC, "cheio"), "disco está cheio"),
        (OSError(errno.EIO, "falha"), "não foi possível gravar no disco"),
    ],
)
def test_rename_failure_counts_only_for_that_file(
    run,
    server: Server,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
    message: str,
) -> None:
    (tmp_path / "a.csv").write_bytes(OLD)
    replace = os.replace

    def fail_for_a(source: Path, target: Path) -> None:
        if target.name == "a.csv":
            raise error
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail_for_a)
    summary = run(server.add("a", Reply()), server.add("b", Reply()), force=True)

    assert message in summary.failed["a.csv"]
    assert summary.downloaded == ["b.csv"]
    assert (tmp_path / "a.csv").read_bytes() == OLD
    assert names(tmp_path) == ["a.csv", "b.csv"]
    assert server.requests == ["/a", "/b"]


def test_write_failure_counts_only_for_that_file(run, server: Server, tmp_path: Path) -> None:
    # Uma pasta no lugar do .part faz a abertura para gravação falhar em qualquer sistema.
    (tmp_path / "a.csv.part").mkdir()
    summary = run(server.add("a", Reply()), server.add("b", Reply()))
    assert "não foi possível gravar" in summary.failed["a.csv"]
    assert summary.downloaded == ["b.csv"]


def test_old_part_file_is_not_reused(run, server: Server, tmp_path: Path) -> None:
    (tmp_path / "a.csv.part").write_bytes(CSV * 2)
    assert run(server.add("a", Reply())).downloaded == ["a.csv"]
    assert (tmp_path / "a.csv").read_bytes() == CSV
    assert names(tmp_path) == ["a.csv"]


def test_interruption_removes_part_file(
    run, server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []

    def interrupt(response: object) -> bytes:
        seen.extend(names(tmp_path))
        raise KeyboardInterrupt

    monkeypatch.setattr(download, "_read_chunk", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(server.add("a", Reply()))
    assert seen == ["a.csv.part"]
    assert names(tmp_path) == []


def test_progress_has_one_line_per_file(
    run, server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [
        server.add("a", Reply()),
        server.add("b", Reply(status=503), Reply()),
        server.add("c", Reply(status=404)),
    ]
    run(files[0])
    capsys.readouterr()
    run(*files)

    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "[1/3] a.csv: já existe, pulado",
        "[2/3] b.csv: o servidor respondeu HTTP 503, nova tentativa em 2 s... baixado (0,0 MB)",
        "[3/3] c.csv: ERRO: o servidor respondeu HTTP 404",
    ]
