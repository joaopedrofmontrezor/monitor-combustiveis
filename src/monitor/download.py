"""Download dos CSVs mensais da ANP para `data/raw/`."""

import errno
import http.client
import os
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

from monitor.config import SourceFile, is_allowed_url

RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"

PACKAGE = "monitor-combustiveis"
TIMEOUT_SECONDS = 30
RETRY_WAITS_SECONDS = (2, 4)
CHUNK_BYTES = 64 * 1024

UTF8_BOM = b"\xef\xbb\xbf"
HEADER_START = b"Regiao - Sigla;Estado - Sigla;"


class DownloadError(Exception):
    """Falha definitiva de um arquivo. A mensagem é mostrada ao usuário."""


class TransientDownloadError(DownloadError):
    """Falha passageira: vale tentar de novo."""


@dataclass
class DownloadSummary:
    """Nomes dos arquivos por resultado. Em `failed`, o valor é a mensagem de erro."""

    downloaded: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)


def download_files(
    files: Sequence[SourceFile],
    raw_dir: Path,
    *,
    force: bool = False,
    is_allowed: Callable[[str], bool] = is_allowed_url,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = TIMEOUT_SECONDS,
) -> DownloadSummary:
    """Baixa os arquivos, um por vez. A falha de um não impede os outros."""
    summary = DownloadSummary()
    for position, file in enumerate(files, start=1):
        print(f"[{position}/{len(files)}] {file.filename}: ", end="", flush=True)
        target = raw_dir / file.filename
        if target.is_file() and not force:
            summary.skipped.append(file.filename)
            print("já existe, pulado", flush=True)
            continue
        try:
            size = _download_with_retries(file.url, target, is_allowed, sleep, timeout)
        except DownloadError as error:
            summary.failed[file.filename] = str(error)
            print(f"ERRO: {error}", flush=True)
        else:
            summary.downloaded.append(file.filename)
            print(f"baixado ({_megabytes(size)})", flush=True)
    return summary


def _download_with_retries(
    url: str,
    target: Path,
    is_allowed: Callable[[str], bool],
    sleep: Callable[[float], None],
    timeout: float,
) -> int:
    for wait in RETRY_WAITS_SECONDS:
        try:
            return _download(url, target, is_allowed, timeout)
        except TransientDownloadError as error:
            print(f"{error}, nova tentativa em {wait} s... ", end="", flush=True)
            sleep(wait)
    return _download(url, target, is_allowed, timeout)


def _download(url: str, target: Path, is_allowed: Callable[[str], bool], timeout: float) -> int:
    part = target.with_name(f"{target.name}.part")
    try:
        with _open(url, timeout) as response:
            if not is_allowed(response.url):
                raise DownloadError(f"redirecionado para um endereço não permitido: {response.url}")
            # Lido antes do corpo, porque o http.client desconta o que já foi lido.
            # É None quando o servidor não informa o tamanho.
            expected = response.length
            size, start = _save(response, part)
        # A leitura em blocos não acusa conexão cortada, por isso o tamanho é conferido aqui.
        if expected is not None and size != expected:
            raise TransientDownloadError(f"arquivo incompleto ({size} de {expected} bytes)")
        if not start.removeprefix(UTF8_BOM).startswith(HEADER_START):
            raise DownloadError("a resposta não é o CSV esperado: o cabeçalho é diferente")
        try:
            os.replace(part, target)
        except OSError as error:
            raise _disk_error(error) from error
        return size
    finally:
        # Vale para erro e para Ctrl+C. Depois do sucesso, o .part já não existe.
        with suppress(OSError):
            part.unlink(missing_ok=True)


def _open(url: str, timeout: float) -> http.client.HTTPResponse:
    request = urllib.request.Request(url, headers={"User-Agent": f"{PACKAGE}/{version(PACKAGE)}"})
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        error.close()
        message = f"o servidor respondeu HTTP {error.code}"
        if error.code == 429 or error.code >= 500:
            raise TransientDownloadError(message) from error
        raise DownloadError(message) from error
    except urllib.error.URLError as error:
        raise _network_error(error.reason) from error
    except UnicodeEncodeError as error:
        raise DownloadError("o URL tem acento ou outro caractere não permitido") from error
    except (OSError, http.client.HTTPException) as error:
        raise _network_error(error) from error


def _save(response: http.client.HTTPResponse, part: Path) -> tuple[int, bytes]:
    """Grava a resposta e devolve o tamanho e os primeiros bytes."""
    size = 0
    start = b""
    try:
        part.parent.mkdir(parents=True, exist_ok=True)
        with part.open("wb") as output:
            while chunk := _read_chunk(response):
                start = start or chunk[: len(UTF8_BOM + HEADER_START)]
                size += len(chunk)
                output.write(chunk)
    except OSError as error:
        # Falha de rede não chega aqui: _read_chunk já a converteu em DownloadError.
        raise _disk_error(error) from error
    return size, start


def _read_chunk(response: http.client.HTTPResponse) -> bytes:
    try:
        return response.read(CHUNK_BYTES)
    except (OSError, http.client.HTTPException) as error:
        raise _network_error(error) from error


def _network_error(reason: object) -> DownloadError:
    if isinstance(reason, ssl.SSLCertVerificationError):
        return DownloadError("o certificado TLS do servidor não é válido")
    if isinstance(reason, TimeoutError):
        return TransientDownloadError("o servidor demorou demais para responder")
    return TransientDownloadError(f"falha de rede ({type(reason).__name__})")


def _disk_error(error: OSError) -> DownloadError:
    if error.errno == errno.ENOSPC:
        return DownloadError("não foi possível gravar: o disco está cheio")
    if isinstance(error, PermissionError):
        return DownloadError(
            "não foi possível gravar: sem permissão ou arquivo aberto em outro programa, "
            "como o Excel"
        )
    return DownloadError(f"não foi possível gravar no disco ({type(error).__name__})")


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB".replace(".", ",")
