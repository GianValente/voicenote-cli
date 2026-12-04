#!/usr/bin/env python3
"""Diarização opcional do VoiceNote CLI ("quem falou quando").

Usa a API da AssemblyAI: o arquivo de áudio é enviado INTEIRO, uma única vez,
num job só — sem fatiar e sem juntar pedaços. O resultado preserva o texto
literal e acrescenta os blocos por locutor.

É um recurso opcional: sem chave da AssemblyAI ele simplesmente não aparece, e
o resto do VoiceNote funciona igual.

Chave (nesta ordem):
  1. variável de ambiente ASSEMBLYAI_API_KEY
  2. arquivo ~/.assemblyai_api_key (em macOS/Linux precisa estar com permissão 600)

A chave nunca é impressa nem colocada em mensagem de erro.

Também roda sozinho:  python diarizar.py caminho/do/audio.m4a
"""

from __future__ import annotations

import argparse
import os
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


KEY_ENV = "ASSEMBLYAI_API_KEY"
KEY_PATH = Path.home() / ".assemblyai_api_key"
DEFAULT_PROVIDER = "assemblyai"
DEFAULT_ENDPOINT = "https://api.assemblyai.com/v2"
POLL_SECONDS = 3.0
POLL_TIMEOUT_SECONDS = 30 * 60


def _data_dir() -> Path:
    override = os.environ.get("VOICENOTE_HOME")
    return Path(override).expanduser() if override else Path.home() / ".voicenote"


# Arquivo de configuração OPCIONAL. Sem ele vale o padrão (AssemblyAI) — e aí
# nem se importa `tomllib`, que só existe a partir do Python 3.11.
CONFIG_PATH = _data_dir() / "diarizacao.toml"


class DiarizationError(RuntimeError):
    """Erro seguro para exibição: nunca carrega credenciais na mensagem."""


@dataclass(frozen=True)
class DiarizationConfig:
    provider: str
    endpoint: str
    poll_seconds: float = POLL_SECONDS
    poll_timeout_seconds: float = POLL_TIMEOUT_SECONDS


@dataclass(frozen=True)
class DiarizationResult:
    text: str
    utterances: list[dict[str, Any]]


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        try:
            import tomli as tomllib  # type: ignore[no-redef]  # alternativa para 3.9/3.10
        except ImportError:
            raise DiarizationError(
                f"o arquivo de configuração {path} só pode ser lido com Python 3.11+ "
                f"(você está no {sys.version_info.major}.{sys.version_info.minor}). "
                "Apague esse arquivo para usar o padrão (AssemblyAI), "
                "ou instale o pacote 'tomli' no mesmo ambiente."
            ) from None
    try:
        with path.open("rb") as config_file:
            return tomllib.load(config_file)
    except (OSError, ValueError) as error:
        raise DiarizationError("não foi possível ler a configuração de diarização") from error


def load_config(path: Path | None = None) -> DiarizationConfig:
    """Lê provedor e endpoint do arquivo de configuração, se existir."""
    path = path or CONFIG_PATH
    values: dict[str, Any] = _load_toml(path) if path.exists() else {}

    provider = str(values.get("provider", DEFAULT_PROVIDER)).strip().lower()
    endpoint = str(values.get("endpoint", DEFAULT_ENDPOINT)).strip().rstrip("/")
    if not provider or not endpoint:
        raise DiarizationError("a configuração de diarização está incompleta")

    try:
        poll_seconds = float(values.get("poll_seconds", POLL_SECONDS))
        poll_timeout_seconds = float(
            values.get("poll_timeout_seconds", POLL_TIMEOUT_SECONDS)
        )
    except (TypeError, ValueError) as error:
        raise DiarizationError("o intervalo da configuração de diarização é inválido") from error

    if poll_seconds < 0 or poll_timeout_seconds <= 0:
        raise DiarizationError("o intervalo da configuração de diarização é inválido")

    return DiarizationConfig(
        provider=provider,
        endpoint=endpoint,
        poll_seconds=poll_seconds,
        poll_timeout_seconds=poll_timeout_seconds,
    )


def _file_permission_ok(mode: int) -> bool:
    # No Windows o st_mode não reflete as permissões de verdade (ACL), então
    # a exigência de 600 só vale em macOS/Linux.
    if os.name == "nt":
        return True
    return mode == 0o600


def _key_from_file(path: Path) -> tuple[str | None, str | None]:
    """(chave, motivo_de_não_ter_chave). Nunca devolve o conteúdo no motivo."""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None, None  # arquivo não existe: não é problema, só ausência

    if not _file_permission_ok(mode):
        return None, (
            f"o arquivo {path} existe mas está com permissão {oct(mode)[2:]}; "
            f"rode: chmod 600 {path}"
        )

    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None, f"não consegui ler o arquivo {path}"

    if not value:
        return None, f"o arquivo {path} está vazio"
    return value, None


def read_api_key(path: Path | None = None) -> str | None:
    """Chave da AssemblyAI: variável de ambiente primeiro, depois o arquivo.

    Retorna ``None`` quando não há chave utilizável, para que o recurso
    opcional possa ser desligado sem erro.
    """
    value = os.environ.get(KEY_ENV, "").strip()
    if value:
        return value
    key, _ = _key_from_file(path or KEY_PATH)
    return key


def key_problem(path: Path | None = None) -> str | None:
    """Por que não há chave (frase pronta pra tela), ou ``None`` se há."""
    if os.environ.get(KEY_ENV, "").strip():
        return None
    path = path or KEY_PATH
    key, reason = _key_from_file(path)
    if key:
        return None
    return reason or f"falta definir a variável {KEY_ENV}"


def load_http_dependency() -> Any:
    """Importa a dependência somente quando a diarização é realmente usada."""
    try:
        import requests
    except ImportError as error:
        raise DiarizationError(
            "falta o pacote 'requests' — rode de novo: pip install -r requirements.txt"
        ) from error
    return requests


def availability(path: Path | None = None) -> str | None:
    """``None`` se a diarização pode rodar agora; senão, o motivo (sem segredo)."""
    problem = key_problem(path)
    if problem:
        return problem
    try:
        load_http_dependency()
    except DiarizationError as error:
        return str(error)
    return None


class AssemblyAIDiarizer:
    """Cliente REST da API de diarização configurada."""

    def __init__(
        self,
        config: DiarizationConfig,
        api_key: str,
        session: Any,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.api_key = api_key
        self.session = session
        self.sleep = sleep
        self.now = now

    def __repr__(self) -> str:  # nunca expor a chave em log/traceback
        return f"AssemblyAIDiarizer(provider={self.config.provider!r})"

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {"authorization": self.api_key}
        if content_type:
            headers["content-type"] = content_type
        return headers

    @staticmethod
    def _json(response: Any) -> dict[str, Any]:
        status_code = getattr(response, "status_code", 0)
        if not 200 <= status_code < 300:
            hint = " (chave recusada? confira ASSEMBLYAI_API_KEY)" if status_code in (401, 403) else ""
            raise DiarizationError(f"o provedor de diarização respondeu HTTP {status_code}{hint}")
        try:
            payload = response.json()
        except (TypeError, ValueError) as error:
            raise DiarizationError("o provedor de diarização devolveu uma resposta inválida") from error
        if not isinstance(payload, dict):
            raise DiarizationError("o provedor de diarização devolveu uma resposta inválida")
        return payload

    def transcribe(
        self, audio_path: Path, speaker_count: int | None = None
    ) -> DiarizationResult:
        """Upload do arquivo inteiro, criação de um job e consulta até terminar.

        ``speaker_count`` é a resposta a "quantas pessoas falam neste áudio?":
        número informado vira ``speakers_expected`` (restrição DURA da
        AssemblyAI — só usar com certeza do número exato); ``None`` (ENTER,
        "não sei") vira ``speaker_options.min_speakers_expected``, o limite
        flexível. Nunca os dois juntos.
        """
        if self.config.provider != DEFAULT_PROVIDER:
            raise DiarizationError(
                f'provedor de diarização não suportado: "{self.config.provider}"'
            )

        try:
            with audio_path.open("rb") as audio_file:
                upload_response = self.session.post(
                    f"{self.config.endpoint}/upload",
                    headers=self._headers("application/octet-stream"),
                    data=audio_file,
                    timeout=120,
                )
        except Exception as error:
            raise DiarizationError(
                f"falha ao enviar o áudio para diarização ({type(error).__name__})"
            ) from None

        upload = self._json(upload_response)
        audio_url = upload.get("upload_url")
        if not isinstance(audio_url, str) or not audio_url:
            raise DiarizationError("o provedor não devolveu a URL do áudio")

        job_payload: dict[str, Any] = {
            "audio_url": audio_url,
            "speaker_labels": True,
            "language_code": "pt",
        }
        if speaker_count is not None:
            job_payload["speakers_expected"] = speaker_count
        else:
            job_payload["speaker_options"] = {"min_speakers_expected": 2}

        try:
            job_response = self.session.post(
                f"{self.config.endpoint}/transcript",
                headers=self._headers("application/json"),
                json=job_payload,
                timeout=120,
            )
        except Exception as error:
            raise DiarizationError(
                f"falha ao criar o job de diarização ({type(error).__name__})"
            ) from None

        job = self._json(job_response)
        transcript_id = job.get("id")
        if not isinstance(transcript_id, str) or not transcript_id:
            raise DiarizationError("o provedor não devolveu o identificador do job")

        deadline = self.now() + self.config.poll_timeout_seconds
        while True:
            try:
                status_response = self.session.get(
                    f"{self.config.endpoint}/transcript/{transcript_id}",
                    headers=self._headers(),
                    timeout=120,
                )
            except Exception as error:
                raise DiarizationError(
                    f"falha ao consultar o job de diarização ({type(error).__name__})"
                ) from None

            status = self._json(status_response)
            state = status.get("status")
            if state == "completed":
                text = status.get("text")
                utterances = status.get("utterances")
                if not isinstance(text, str) or not isinstance(utterances, list):
                    raise DiarizationError("o provedor devolveu um resultado incompleto")
                return DiarizationResult(text=text, utterances=utterances)

            if state == "error":
                raise DiarizationError("o provedor não conseguiu diarizar o áudio")

            if self.now() >= deadline:
                raise DiarizationError("o job de diarização excedeu o tempo limite")

            self.sleep(self.config.poll_seconds)


def _format_time(milliseconds: Any) -> str:
    try:
        total_seconds = max(0, int(float(milliseconds) / 1000))
    except (TypeError, ValueError):
        total_seconds = 0
    minutes, seconds = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def render_markdown(audio_path: Path, result: DiarizationResult) -> str:
    """Mantém o texto literal e acrescenta a apresentação por locutor."""
    lines = [
        f"# Diarização — {audio_path.stem}",
        "",
        "**Modo:** conversa em grupo · arquivo inteiro · AssemblyAI",
        f"**Arquivo original:** {audio_path.name}",
        "",
        "## Texto literal",
        "",
        result.text,
        "",
        "## Texto com locutores",
        "",
    ]

    for utterance in result.utterances:
        if not isinstance(utterance, dict):
            continue
        speaker = str(utterance.get("speaker", "?"))
        text = str(utterance.get("text", "")).strip()
        if not text:
            continue
        start = _format_time(utterance.get("start", 0))
        end = _format_time(utterance.get("end", 0))
        lines.append(f"**Locutor {speaker}** ({start}–{end}): {text}")

    return "\n".join(lines) + "\n"


def resolve_output_path(audio_path: Path, output: Path | None) -> Path:
    if output is not None:
        return output
    return _data_dir() / "transcripts" / f"{audio_path.stem}_diarizacao.md"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Diariza um arquivo de áudio inteiro (AssemblyAI), em um único job."
    )
    parser.add_argument("audio", type=Path, help="arquivo de áudio a ser diarizado")
    parser.add_argument("--config", type=Path, default=None, help="config TOML (opcional)")
    parser.add_argument("--output", type=Path, help="arquivo Markdown de saída")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if not args.audio.is_file():
        print(f"Arquivo de áudio não encontrado: {args.audio}")
        return 1

    api_key = read_api_key()
    if api_key is None:
        print(f"Diarização opcional desativada: {key_problem()}.")
        return 0

    try:
        config = load_config(args.config)
        requests = load_http_dependency()
        diarizer = AssemblyAIDiarizer(config, api_key, requests)
        result = diarizer.transcribe(args.audio)
        output_path = resolve_output_path(args.audio, args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(render_markdown(args.audio, result), encoding="utf-8")
    except DiarizationError as error:
        print(f"Diarização opcional não concluída: {error}")
        return 0
    except OSError:
        print("Diarização opcional não conseguiu salvar o resultado.")
        return 0

    print(f"Diarização concluída: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
