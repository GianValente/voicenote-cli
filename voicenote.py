#!/usr/bin/env python3
"""
VoiceNote CLI — grave uma nota de voz no terminal e receba o texto.

Grava (ou pega arquivos de uma fila), transcreve pela OpenAI, salva em .md e
copia pro clipboard. Opcionais:
  - diarização ("quem falou quando") pela AssemblyAI, em diarizar.py;
  - transformação do texto: Documentar (vira ata) ou Comunicar (vira mensagem),
    com até 3 retransformações guiadas por uma instrução sua.

Gravação e clipboard detectam o sistema operacional (macOS / Linux / Windows).
O backend de áudio pode ser forçado com VOICENOTE_AUDIO_BACKEND
(avfoundation | pulse | alsa | dshow). Os dados ficam em ~/.voicenote
(ou em $VOICENOTE_HOME).

⚠️ Testado ao vivo em macOS. Linux e Windows: ver README, seção Compatibilidade.
"""

from __future__ import annotations

__version__ = "0.3.0"
VERSAO = __version__

# 🔴 --version responde AQUI, antes de qualquer import, e isso é a diferença
# entre a flag servir e não servir. Quem pergunta a versão quase sempre está
# com um problema — e o problema mais comum deste CLI é justamente uma
# dependência que não carrega (ex.: `ImportError: ... incompatible architecture`).
import sys as _sys

if __name__ == "__main__" and ("--version" in _sys.argv[1:] or "-V" in _sys.argv[1:]):
    print(f"VoiceNote CLI {__version__}")
    raise SystemExit(0)

from pathlib import Path
from datetime import datetime
from dataclasses import dataclass
import platform
import subprocess
import shutil
import os
import re
import sys
import threading
import time

import diarizar
from laco import find_loop, resolve_loops  # vigia de laço de repetição na transcrição


# =========================
# CONFIGURAÇÕES
# =========================

# Onde ficam os dados do usuário (fila, transcrições, áudios processados).
#
# ⚠️ POR QUE ISSO NÃO É a pasta do clone: se os dados nascessem dentro da árvore de
# trabalho do git, um `git clean -fdx` — exatamente o que se digita quando alguém
# manda "limpa tudo e clona de novo" — apagaria as transcrições junto (arquivo
# ignorado também vai). E um arquivo novo no repo com nome colidindo travaria o
# `git pull` sem a pessoa entender por quê.
#
# A ordem de resolução nunca surpreende quem já usa:
#   1. $VOICENOTE_HOME, se definido
#   2. ~/.voicenote, se já existir
#   3. a pasta antiga (~/voicenote-cli), se tiver dado dentro → segue funcionando, com aviso
#   4. ~/.voicenote (cria)
LEGACY_BASE_DIR = Path.home() / "voicenote-cli"
DEFAULT_BASE_DIR = Path.home() / ".voicenote"


def resolve_base_dir() -> Path:
    override = os.getenv("VOICENOTE_HOME")
    if override:
        return Path(override).expanduser()

    if DEFAULT_BASE_DIR.exists():
        return DEFAULT_BASE_DIR

    tem_dado = any(
        (LEGACY_BASE_DIR / nome).exists()
        for nome in ("fila", "transcripts", "processados", "temp")
    )
    if tem_dado:
        # O aviso só aparece onde o risco EXISTE: quando a pasta de dados é mesmo uma
        # árvore de git. Banner diário sem risco vira ruído que a pessoa aprende a não ler.
        if (LEGACY_BASE_DIR / ".git").exists():
            print(f"⚠️  Seus dados estão dentro do clone do git ({LEGACY_BASE_DIR}).")
            print("   Um `git clean -fdx` aí apaga transcrição junto. Pra separar:")
            print(f"     mkdir -p {DEFAULT_BASE_DIR} && mv {LEGACY_BASE_DIR}/{{fila,transcripts,processados,temp}} {DEFAULT_BASE_DIR}/")
        return LEGACY_BASE_DIR

    return DEFAULT_BASE_DIR


BASE_DIR = resolve_base_dir()

FILA_DIR = BASE_DIR / "fila"
TRANSCRIPTS_DIR = BASE_DIR / "transcripts"
PROCESSADOS_DIR = BASE_DIR / "processados"
TEMP_DIR = BASE_DIR / "temp"

# PONTO DE TROCA DE PROVEDOR (transcrição e transformação):
#   VOICENOTE_TRANSCRIBE_MODEL / VOICENOTE_FORMAT_MODEL trocam o nome do modelo;
#   OPENAI_BASE_URL (lida pelo próprio SDK `openai`) aponta o cliente pra qualquer
#   servidor compatível com a API da OpenAI. O MESMO cliente faz as duas coisas, então
#   a mesma base vale pra transcrição e pra transformação.
MODEL = "gpt-4o-mini-transcribe"  # padrão da transcrição


def transcribe_model() -> str:
    """Modelo de transcrição: VOICENOTE_TRANSCRIBE_MODEL, ou o padrão MODEL."""
    return (os.getenv("VOICENOTE_TRANSCRIBE_MODEL") or "").strip() or MODEL

SUPPORTED_EXTENSIONS = [".m4a", ".mp3", ".wav", ".mp4", ".mpeg", ".mpga", ".webm"]

MAX_FILE_MB = 24
# O modelo de transcrição trunca a saída por volta de 8–11 min de áudio (limite do modelo,
# independente do tamanho do arquivo). Por isso fatiamos por DURAÇÃO, com margem abaixo
# desse teto — não só por tamanho. Um chunk de 6 min em AAC 128k dá ~5,6 MB (folga no upload).
CHUNK_SECONDS = 6 * 60
SILENCE_THRESHOLD_DB = -45
SILENCE_WARNING_SECONDS = 10

# A escolha entre falar sozinho e conversa em grupo é SEMPRE explícita. Nada de deduzir
# pelo nome do arquivo ou pela extensão: resposta inválida continua inválida até a
# pessoa escolher um dos dois modos.
MODE_INDIVIDUAL = "individual"
MODE_GROUP = "group"
TRANSCRIPTION_MODES = [
    ("1", "Individual", MODE_INDIVIDUAL),
    ("2", "Conversa em grupo", MODE_GROUP),
]

TRANSFORMATION_NOT_OFFERED = "not-offered"
TRANSFORMATION_SKIPPED = "skipped"
TRANSFORMATION_APPLIED = "applied"
TRANSFORMATION_SHORT = "short"
TRANSFORMATION_NOOP = "noop"
TRANSFORMATION_ERROR = "error"


@dataclass(frozen=True)
class ProcessOutcome:
    """Resultado verificável de um arquivo processado.

    O ``__bool__`` mantém compatível quem só precisa saber se deu certo; a fila
    usa os campos pra não deduzir sucesso só porque o áudio mudou de pasta.
    """

    success: bool
    mode: str
    transformation: str = TRANSFORMATION_NOT_OFFERED
    error: str | None = None

    def __bool__(self) -> bool:
        return self.success


# Corte no silêncio (emendas limpas). Cortar em 6:00 cravados cai no meio de uma palavra:
# o modelo recebe meia palavra em cada ponta e "completa" o fragmento — sai palavra inventada,
# palavra perdida ou frase duplicada, uma vez por emenda. Aqui o ponto de corte é empurrado
# pro silêncio mais próximo do alvo, dentro de uma janela.
# O limiar de silêncio NÃO é fixo (um valor cravado ou não acha pausa nenhuma ou marca o áudio
# inteiro) e também NÃO dá pra deduzir do volume médio: medindo gravações reais, o piso de
# ruído variou de -50 a -35 dB SEM acompanhar a média. Por isso o limiar é PROCURADO: começa
# estrito e afrouxa até as pausas aparecerem. Cada passe é só análise, então a busca é barata.
CUT_SILENCE_BELOW_MEAN_DB = 20   # ponto de PARTIDA da busca: 20 dB abaixo do volume médio
CUT_SILENCE_DB_RANGE = (-50, -20)  # ...limitado a esta faixa, pra não degenerar nos extremos
CUT_SILENCE_DB_STEP = 5          # de quanto em quanto afrouxa quando não aparece pausa
CUT_SILENCE_DB_CEILING = -30     # teto da busca: acima disso, fala baixa já conta como silêncio
CUT_SILENCE_MIN_SECONDS = 0.2    # a pausa entre duas palavras já basta pra emendar limpo
CUT_SEARCH_WINDOW = 45           # o quanto o corte pode andar pra achar silêncio (±s)
CUT_MIN_CHUNK_SECONDS = 60       # nenhuma parte menor que isso (evita rabinho inútil)

TRANSCRIPTION_PROMPT = """
Transcrição em português brasileiro.
A fala pode ser espontânea, com vícios de linguagem como "né", "tipo", "enfim".
Preserve o conteúdo original da fala.
Não resuma.
Não transforme em texto formal.
Mantenha nomes próprios, termos técnicos e palavras em inglês quando forem usados.
"""

# Vocabulário opcional: nomes próprios que o modelo de transcrição costuma errar.
# Um termo por linha em ~/.voicenote/vocabulario.txt (linhas com # são comentário;
# o que vem depois de "|" é ignorado). Arquivo ausente ou vazio = prompt padrão.
VOCABULARIO_PATH = BASE_DIR / "vocabulario.txt"


def carregar_vocabulario(path: Path | None = None) -> dict[str, list[str]]:
    """Lê o vocabulário: {grafia certa: [grafias erradas já vistas]}."""
    try:
        linhas = (path or VOCABULARIO_PATH).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    vocabulario = {}
    for linha in linhas:
        linha = linha.split("#", 1)[0].strip()
        if not linha:
            continue
        certo, _, errados = linha.partition("|")
        if certo.strip():
            vocabulario[certo.strip()] = [e.strip() for e in errados.split(",") if e.strip()]
    return vocabulario


def montar_prompt_transcricao(vocabulario: dict[str, list[str]] | None = None) -> str:
    termos = list((carregar_vocabulario() if vocabulario is None else vocabulario).keys())
    prompt = TRANSCRIPTION_PROMPT.strip()
    if termos:
        prompt += ("\nVocabulário: se algum destes nomes for dito, use esta grafia: "
                   + ", ".join(termos) + ".")
    return prompt


# =========================
# SISTEMA OPERACIONAL / BACKEND DE ÁUDIO
# =========================

SYSTEM = platform.system()  # "Darwin" (macOS) | "Linux" | "Windows"
AUDIO_BACKENDS = {"avfoundation", "pulse", "alsa", "dshow"}


def audio_backend() -> str:
    """Backend de entrada do ffmpeg pra gravar. VOICENOTE_AUDIO_BACKEND sobrepõe."""
    forced = os.getenv("VOICENOTE_AUDIO_BACKEND", "").strip().lower()
    if forced in AUDIO_BACKENDS:
        return forced
    if SYSTEM == "Darwin":
        return "avfoundation"
    if SYSTEM == "Windows":
        return "dshow"
    return "pulse"  # Linux: PulseAudio/PipeWire é o mais comum (VOICENOTE_AUDIO_BACKEND=alsa se preferir)


def ffmpeg_install_hint() -> str:
    if SYSTEM == "Darwin":
        return "Instale com: brew install ffmpeg"
    if SYSTEM == "Windows":
        return ("Instale com: winget install Gyan.FFmpeg  (ou: choco install ffmpeg)\n"
                "Depois FECHE e abra o terminal de novo, pra ele enxergar o ffmpeg no PATH.")
    return ("Instale com o gerenciador da sua distro, por exemplo:\n"
            "  Debian/Ubuntu: sudo apt install ffmpeg\n"
            "  Fedora:        sudo dnf install ffmpeg   (pode exigir o repositório RPM Fusion)\n"
            "  Arch:          sudo pacman -S ffmpeg")


def ffmpeg_input_args(device: str) -> list[str]:
    """Monta os args de ENTRADA do ffmpeg conforme o backend do SO."""
    backend = audio_backend()
    if backend == "avfoundation":
        # macOS: só áudio é ":<índice>"
        return ["-f", "avfoundation", "-i", f":{device}"]
    if backend == "dshow":
        # Windows: nome EXATO do dispositivo
        return ["-f", "dshow", "-i", f"audio={device}"]
    if backend == "alsa":
        return ["-f", "alsa", "-i", device or "default"]
    return ["-f", "pulse", "-i", device or "default"]


# =========================
# ERROS SEM SEGREDO
# =========================

# Mensagem de erro de provedor às vezes ecoa a chave (inteira ou mascarada) ou o corpo
# bruto da resposta. Nada disso pode ir pra tela nem pro resultado guardado: a pessoa
# cola a saída do terminal numa issue pública. TODA mensagem de erro passa por aqui.
_SECRET_PATTERN = re.compile(r"sk-[A-Za-z0-9_\-\*\.]+")
_SECRET_ENVS = ("OPENAI_API_KEY", "ASSEMBLYAI_API_KEY")


def mask_secrets(text: str) -> str:
    """Troca por [chave oculta] qualquer `sk-...` e o valor literal das chaves do ambiente."""
    text = str(text)
    for name in _SECRET_ENVS:
        value = (os.environ.get(name) or "").strip()
        if len(value) >= 8:
            text = text.replace(value, "[chave oculta]")
    return _SECRET_PATTERN.sub("[chave oculta]", text)


def safe_error(error: BaseException) -> str:
    """`Tipo: mensagem` mascarada, sem o corpo bruto da resposta. Se a exceção traz o
    código HTTP (status_code), ele vai junto — é o que ajuda a diagnosticar."""
    status = getattr(error, "status_code", None)
    prefix = f"{type(error).__name__}" + (f" (HTTP {status})" if isinstance(status, int) else "")
    message = mask_secrets(str(error)).strip()
    if len(message) > 500:
        message = message[:500] + "…"
    return f"{prefix}: {message}" if message else prefix


# =========================
# PREPARAÇÃO
# =========================

def ensure_directories():
    for directory in [FILA_DIR, TRANSCRIPTS_DIR, PROCESSADOS_DIR, TEMP_DIR]:
        directory.mkdir(parents=True, exist_ok=True)


def check_ffmpeg():
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        print(f"Erro: {', '.join(missing)} não encontrado(s).")
        print(ffmpeg_install_hint())
        sys.exit(1)


def check_api_key():
    if not os.getenv("OPENAI_API_KEY"):
        print("Erro: variável OPENAI_API_KEY não configurada.")
        if SYSTEM == "Windows":
            print('Configure (PowerShell): $env:OPENAI_API_KEY="sua_chave_aqui"')
        else:
            print('Configure com: export OPENAI_API_KEY="sua_chave_aqui"')
        print("Detalhes no README, seção Chaves de API.")
        sys.exit(1)


def file_size_mb(path: Path) -> float:
    return path.stat().st_size / (1024 * 1024)


def audio_duration_seconds(path: Path) -> float:
    """Duração do áudio em segundos via ffprobe. Retorna 0.0 se não conseguir ler
    (aí o fluxo cai no gatilho por tamanho como fallback)."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        return 0.0

    try:
        return float(result.stdout.strip())
    except (ValueError, AttributeError):
        return 0.0


def safe_stem(path: Path) -> str:
    return path.stem.replace(" ", "_")


def get_audio_files_from_queue() -> list[Path]:
    files = []
    for ext in SUPPORTED_EXTENSIONS:
        files.extend(FILA_DIR.glob(f"*{ext}"))
    return sorted(files)


def flush_input_buffer():
    """Descarta o que ficou digitado no buffer do teclado.
    Tecla batida por engano enquanto o ffmpeg encerra o arquivo fica pendurada no
    buffer e é lida pela PRÓXIMA pergunta — e uma resposta que a pessoa não deu
    vira decisão."""
    if not sys.stdin.isatty():
        return
    try:
        if SYSTEM == "Windows":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getch()
        else:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass


def ask_yes_no(prompt: str) -> bool:
    """Pergunta s/n limpando o buffer antes e PERGUNTANDO DE NOVO se não entender.
    Resposta desconhecida nunca vira "não" calado."""
    flush_input_buffer()

    while True:
        answer = input(prompt).strip().lower()

        if answer in ["", "s", "sim", "y", "yes"]:
            return True

        if answer in ["n", "nao", "não", "no"]:
            return False

        print(f'Não entendi "{answer}". Responda s (sim) ou n (não).')


def choose_transcription_mode() -> str:
    """Escolhe explicitamente entre transcrição individual e conversa em grupo.

    Sem chave da AssemblyAI (ou sem `requests`), a diarização não pode rodar:
    em vez de oferecer uma opção que termina em erro, avisa uma vez o motivo e
    segue no modo Individual.
    """
    indisponivel = diarizar.availability()
    if indisponivel:
        print("\nModo: Individual. (Conversa em grupo/diarização está desligada: "
              f"{indisponivel}. É opcional — veja o README.)")
        return MODE_INDIVIDUAL

    print("\n------------------------------------------------------------")
    print("QUEM ESTÁ FALANDO?")
    print("------------------------------------------------------------")
    for key, label, _ in TRANSCRIPTION_MODES:
        print(f"  {key}. {label}")

    while True:
        flush_input_buffer()
        answer = input("\nModo: ").strip()
        for key, _, mode in TRANSCRIPTION_MODES:
            if answer == key:
                return mode
        print('Não entendi. Escolha 1 (Individual) ou 2 (Conversa em grupo).')


# =========================
# DISPOSITIVOS E GRAVAÇÃO
# =========================

def enumerate_audio_devices() -> list[tuple[str, str]]:
    """Retorna [(token, nome)] dos dispositivos de entrada, conforme o backend.
    Re-executa a listagem a cada chamada: a lista muda em tempo real (no macOS um
    dispositivo virtual que aparece/some reordena os índices).
    - avfoundation: token = índice ('0'); nome = rótulo do device.
    - dshow: token = nome; nome = nome (o Windows já casa por nome).
    - pulse/alsa: [] (o token já é o nome/'default', que não sofre reordenação)."""
    backend = audio_backend()

    try:
        if backend == "avfoundation":
            result = subprocess.run(
                ["ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace",
            )
            devices = []
            show_audio = False
            for line in result.stderr.splitlines():
                if "AVFoundation audio devices:" in line:
                    show_audio = True
                    continue
                if show_audio:
                    if "Error opening input" in line:
                        break
                    # formato: "[AVFoundation indev @ 0x...] [0] Nome do device"
                    match = re.search(r"\]\s*\[(\d+)\]\s*(.+)", line)
                    if match:
                        devices.append((match.group(1), match.group(2).strip()))
            return devices

        if backend == "dshow":
            result = subprocess.run(
                ["ffmpeg", "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace",
            )
            devices = []
            for line in result.stderr.splitlines():
                if "(audio)" in line and '"' in line:
                    name = line.split('"')[1]
                    devices.append((name, name))
            return devices
    except OSError:
        return []

    return []


def list_audio_devices():
    """Lista (best-effort) os dispositivos de entrada conforme o backend do SO."""
    backend = audio_backend()
    print(f"\nDispositivos de áudio disponíveis (backend: {backend}):\n")

    if backend in ("avfoundation", "dshow"):
        devices = enumerate_audio_devices()
        if devices:
            for token, name in devices:
                print(f"  [{token}] {name}" if backend == "avfoundation" else f"  {name}")
        else:
            print("  (não foi possível listar)")
        if backend == "dshow":
            print("\n(Use o nome EXATO, sem as aspas, como dispositivo.)")

    else:  # pulse / alsa
        try:
            result = subprocess.run(
                ["ffmpeg", "-hide_banner", "-sources", backend],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace",
            )
            out = (result.stdout + result.stderr).strip()
        except OSError:
            out = ""
        if out:
            print(out)
        else:
            print('  (não foi possível listar — use "default" ou o nome da fonte)')
        if backend == "pulse":
            print('\nDica: ENTER usa a entrada padrão do sistema ("default"). '
                  "Pra ver os nomes das fontes: pactl list short sources")

    print()


def choose_audio_device() -> tuple[str, str]:
    """Pergunta o dispositivo conforme o backend. Retorna (token, nome_legível).
    O token vai pro ffmpeg; o NOME é o que guardamos pra re-achar o device se a
    lista reordenar entre gravações (ver resolve_audio_device)."""
    backend = audio_backend()

    if backend == "avfoundation":
        devices = enumerate_audio_devices()
        print("\nDispositivos de áudio disponíveis:\n")
        if devices:
            for index, name in devices:
                print(f"  [{index}] {name}")
        else:
            print("  (não foi possível listar — tente o índice 0)")
        print()
        flush_input_buffer()
        index = input("Digite o número do microfone que deseja usar [0]: ").strip() or "0"
        name = next((n for i, n in devices if i == index), None) or f"índice {index}"
        return index, name

    if backend == "dshow":
        devices = enumerate_audio_devices()
        print("\nDispositivos de áudio disponíveis:\n")
        if devices:
            for number, (_, name) in enumerate(devices, start=1):
                print(f"  [{number}] {name}")
        else:
            print("  (não foi possível listar — digite o nome exato do microfone)")
        print()
        flush_input_buffer()
        while True:
            answer = input("Digite o número (ou o NOME EXATO) do microfone [1]: ").strip() or "1"
            if answer.isdigit() and devices:
                number = int(answer)
                if 1 <= number <= len(devices):
                    name = devices[number - 1][1]
                    return name, name
                print(f"Escolha um número de 1 a {len(devices)}.")
                continue
            if answer.isdigit():
                print("Não consegui listar; digite o nome exato do dispositivo.")
                continue
            return answer, answer

    # pulse / alsa
    list_audio_devices()
    flush_input_buffer()
    token = input("Digite a fonte/dispositivo [default]: ").strip() or "default"
    return token, token


def resolve_audio_device(name: str, previous_token: str) -> str | None:
    """Re-enumera e devolve o token atual do dispositivo chamado `name`.
    - avfoundation/dshow: acha pelo nome (o índice do avfoundation muda em tempo real).
    - Lista vazia (pulse/alsa, ou falha ao listar): devolve o token anterior.
    - Enumerou mas o device sumiu: None (o chamador re-pergunta)."""
    devices = enumerate_audio_devices()
    if not devices:
        return previous_token
    for token, dev_name in devices:
        if dev_name == name:
            return token
    return None


def stop_ffmpeg(process) -> None:
    """Encerra o ffmpeg com elegância (`q` fecha o arquivo direito); se não der,
    terminate; se nem isso, kill. Nunca deixa processo órfão."""
    if process.poll() is not None:
        return
    try:
        process.stdin.write("q\n")
        process.stdin.flush()
        process.wait(timeout=5)
        return
    except Exception:
        pass
    try:
        process.terminate()
        process.wait(timeout=5)
    except Exception:
        process.kill()
        process.wait()


def record_audio(audio_device: str) -> Path | None:
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    audio_path = FILA_DIR / f"voicenote_{timestamp}.m4a"

    command = [
        "ffmpeg",
        "-y",
        *ffmpeg_input_args(audio_device),
        "-af", "astats=metadata=1:reset=1,ametadata=mode=print:key=lavfi.astats.Overall.RMS_level",
        "-acodec", "aac",
        "-b:a", "128k",
        str(audio_path),
    ]

    print("\n============================================================")
    print("GRAVAÇÃO INICIADA")
    print("============================================================")
    print(f"Arquivo: {audio_path}")
    print("Fale normalmente.")
    print("Quando quiser parar, aperte ENTER.")
    print("============================================================\n")

    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    recording = True
    start_time = time.time()
    stderr_tail: list[str] = []  # últimas linhas do ffmpeg, pra explicar se ele morrer cedo

    audio_state = {
        "last_db": None,
        "last_audio_time": time.time(),
        "last_warning_time": 0,
    }

    def db_to_bar(db_value):
        """Converte volume em dB pra uma barrinha simples."""
        if db_value is None:
            return "░░░░░░░░░░", "aguardando"
        if db_value < -55:
            level, status = 0, "baixo"
        elif db_value < -45:
            level, status = 2, "baixo"
        elif db_value < -35:
            level, status = 4, "ok"
        elif db_value < -25:
            level, status = 6, "ok"
        elif db_value < -15:
            level, status = 8, "alto"
        else:
            level, status = 10, "alto"
        return "█" * level + "░" * (10 - level), status

    def read_audio_levels():
        while recording:
            line = process.stderr.readline()
            if not line:
                if process.poll() is not None:
                    break
                continue
            marker = "lavfi.astats.Overall.RMS_level="
            if marker in line:
                try:
                    db_value = float(line.split(marker, 1)[1].strip())
                    audio_state["last_db"] = db_value
                    if db_value > SILENCE_THRESHOLD_DB:
                        audio_state["last_audio_time"] = time.time()
                except ValueError:
                    pass
            else:
                stderr_tail.append(line.rstrip())
                del stderr_tail[:-8]

    def show_timer_and_audio_feedback():
        while recording and process.poll() is None:
            elapsed = int(time.time() - start_time)
            minutes, seconds = elapsed // 60, elapsed % 60

            db_value = audio_state["last_db"]
            bar, status = db_to_bar(db_value)
            db_display = "--" if db_value is None else f"{db_value:.0f} dB"

            silence_seconds = int(time.time() - audio_state["last_audio_time"])

            print(
                f"\rGravando... {minutes:02d}:{seconds:02d} | áudio: {bar} {status} ({db_display})",
                end="", flush=True,
            )

            if silence_seconds >= SILENCE_WARNING_SECONDS:
                now = time.time()
                if now - audio_state["last_warning_time"] >= SILENCE_WARNING_SECONDS:
                    print(
                        f"\n⚠️  Pouco ou nenhum áudio relevante nos últimos "
                        f"{SILENCE_WARNING_SECONDS} segundos. "
                        "Verifique se o microfone correto está selecionado."
                    )
                    audio_state["last_warning_time"] = now

            time.sleep(1)
        if recording and process.poll() is not None:
            print("\n⚠️  O ffmpeg parou de gravar sozinho. Aperte ENTER pra ver o motivo.")

    level_thread = threading.Thread(target=read_audio_levels, daemon=True)
    level_thread.start()
    timer_thread = threading.Thread(target=show_timer_and_audio_feedback, daemon=True)
    timer_thread.start()

    ffmpeg_was_running = True
    try:
        # Tecla batida antes daqui não pode encerrar a gravação recém-começada.
        flush_input_buffer()
        input()
    finally:
        # Ctrl+C ou fim da entrada (EOF) no meio da espera NÃO pode deixar o ffmpeg
        # gravando órfão em segundo plano: encerra sempre, e só então deixa a exceção subir.
        recording = False
        print("\nEncerrando gravação...")
        ffmpeg_was_running = process.poll() is None
        stop_ffmpeg(process)

    if not ffmpeg_was_running and process.returncode != 0:
        level_thread.join(timeout=1)
        print(f"\n⚠️  O ffmpeg terminou com erro (código {process.returncode}). Últimas linhas:")
        for line in stderr_tail[-5:]:
            print(f"   {line}")
        print("Confira o microfone na opção 3 do menu, ou force outro backend com "
              "VOICENOTE_AUDIO_BACKEND (ver README).")

    if not audio_path.exists() or audio_path.stat().st_size == 0:
        audio_path.unlink(missing_ok=True)
        print("\nNenhum áudio foi gravado.")
        return None

    print("\nGravação finalizada.")
    print(f"Áudio salvo em: {audio_path}")

    return audio_path


# =========================
# FATIAMENTO
# =========================

def silence_threshold_db(audio_path: Path) -> float:
    """Limiar de silêncio em dB, derivado do volume médio da própria gravação.
    Cai no meio da faixa se o ffmpeg não reportar a média."""
    floor_db, ceil_db = CUT_SILENCE_DB_RANGE
    try:
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(audio_path),
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        for line in result.stderr.splitlines():
            if "mean_volume:" in line:
                mean = float(line.split("mean_volume:")[1].split()[0])
                return max(floor_db, min(ceil_db, mean - CUT_SILENCE_BELOW_MEAN_DB))
    except (OSError, ValueError, IndexError):
        pass
    return (floor_db + ceil_db) / 2


def detect_silences(audio_path: Path, threshold_db: float) -> list[tuple[float, float]]:
    """Trechos de silêncio (início, fim) em segundos, pelo filtro silencedetect do ffmpeg.

    É um passe de análise: não reencoda nada, só lê o áudio.
    Retorna [] em qualquer falha — aí o fatiamento cai no corte por tempo fixo."""
    command = [
        "ffmpeg", "-hide_banner", "-nostats",
        "-i", str(audio_path),
        "-af", f"silencedetect=noise={threshold_db}dB:d={CUT_SILENCE_MIN_SECONDS}",
        "-f", "null", "-",
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
    except OSError:
        return []

    # o filtro escreve no stderr: "... silence_start: 12.34" / "... silence_end: 13.02 | ..."
    silences: list[tuple[float, float]] = []
    start: float | None = None
    for line in result.stderr.splitlines():
        try:
            if "silence_start:" in line:
                start = float(line.split("silence_start:")[1].split()[0])
            elif "silence_end:" in line and start is not None:
                silences.append((start, float(line.split("silence_end:")[1].split()[0])))
                start = None
        except (ValueError, IndexError):
            start = None  # linha estranha: ignora o par e segue
    return silences


def cut_points(duration: float, silences: list[tuple[float, float]]) -> tuple[list[float], int]:
    """Onde cortar: a cada ~CHUNK_SECONDS, deslocando pro MEIO do silêncio mais próximo.

    Cada alvo é medido a partir do corte anterior (e não do relógio do arquivo), pra um
    deslocamento não encurtar a parte seguinte. Sem silêncio na janela, corta no alvo.

    Devolve (pontos, quantos caíram em pausa) — sem o segundo número, quem chama não
    distingue "3 cortes no silêncio" de "3 cortes no relógio"."""
    points: list[float] = []
    silence_hits = 0
    target = CHUNK_SECONDS
    while target < duration - CUT_MIN_CHUNK_SECONDS:
        previous = points[-1] if points else 0.0
        best: float | None = None
        for silence_start, silence_end in silences:
            middle = (silence_start + silence_end) / 2
            if abs(middle - target) > CUT_SEARCH_WINDOW:
                continue
            if middle - previous < CUT_MIN_CHUNK_SECONDS:
                continue
            if best is None or abs(middle - target) < abs(best - target):
                best = middle
        point = best if best is not None else target
        if best is not None:
            silence_hits += 1
        points.append(point)
        target = point + CHUNK_SECONDS
    return points, silence_hits


def plan_cuts(audio_path: Path, duration: float) -> tuple[list[float], int, float]:
    """Pontos de corte, afrouxando o limiar de silêncio até as pausas aparecerem.

    Parte do limiar derivado do volume médio (o mais estrito) e afrouxa de
    CUT_SILENCE_DB_STEP em CUT_SILENCE_DB_STEP até TODO corte cair numa pausa. Para no
    primeiro limiar que cobre tudo — o que menos arrisca confundir fala baixa com
    silêncio — e nunca passa de CUT_SILENCE_DB_CEILING.
    Devolve (pontos, quantos em pausa, limiar usado)."""
    threshold = silence_threshold_db(audio_path)
    best: tuple[list[float], int, float] = ([], -1, threshold)

    while True:
        points, hits = cut_points(duration, detect_silences(audio_path, threshold))

        if hits > best[1]:
            best = (points, hits, threshold)

        if hits == len(points) or threshold >= CUT_SILENCE_DB_CEILING:
            break

        threshold = min(threshold + CUT_SILENCE_DB_STEP, CUT_SILENCE_DB_CEILING)

    points, hits, threshold = best
    return points, max(hits, 0), threshold


def audio_codec(path: Path) -> str:
    """Codec da 1ª trilha de áudio (ex.: 'aac', 'pcm_s16le', 'mp3'), ou '' se não der pra ler."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0",
             "-show_entries", "stream=codec_name",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except OSError:
        return ""
    return result.stdout.strip().lower()


def segment_codec_args(audio_path: Path) -> list[str]:
    """Como gravar os pedaços .m4a. AAC entra em .m4a sem recodificar (`-c copy`, rápido e
    sem perda). Qualquer outro codec (WAV/PCM, MP3, Opus do .webm…) NÃO cabe em .m4a por
    cópia — o ffmpeg falha —, então é recodificado pra AAC. `-vn` descarta vídeo de .mp4."""
    if audio_codec(audio_path) == "aac":
        return ["-vn", "-c:a", "copy"]
    return ["-vn", "-c:a", "aac", "-b:a", "128k"]


def split_audio(audio_path: Path) -> list[Path]:
    print("\nÁudio longo detectado.")
    print("Fatiando em partes menores para não perder o final...")

    chunk_folder = TEMP_DIR / safe_stem(audio_path)
    chunk_folder.mkdir(parents=True, exist_ok=True)

    output_pattern = chunk_folder / f"{safe_stem(audio_path)}_parte_%03d.m4a"

    duration = audio_duration_seconds(audio_path)
    points, silence_hits, threshold = plan_cuts(audio_path, duration) if duration else ([], 0, 0.0)

    if silence_hits:
        if silence_hits == len(points):
            print(f"Cortando em {silence_hits} pausa(s) da fala (silêncio abaixo de "
                  f"{threshold:.0f} dB), para não partir palavras.")
        else:
            print(f"Cortando em {len(points)} ponto(s): {silence_hits} em pausa da fala, "
                  f"{len(points) - silence_hits} no tempo (sem pausa por perto).")
        segment_args = ["-segment_times", ",".join(f"{p:.3f}" for p in points)]
    else:
        print("Nenhuma pausa utilizável encontrada — cortando por tempo.")
        segment_args = ["-segment_time", str(CHUNK_SECONDS)]

    command = [
        "ffmpeg",
        "-y",
        "-i", str(audio_path),
        "-f", "segment",
        *segment_args,
        # -reset_timestamps 1: cada parte recomeça em 0 e reporta a SUA duração real.
        # Sem isso, os pedaços herdam a duração do arquivo inteiro e o modelo trunca igual.
        "-reset_timestamps", "1",
        *segment_codec_args(audio_path),
        str(output_pattern),
    ]

    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    chunks = sorted(chunk_folder.glob("*.m4a"))
    if not chunks:
        raise RuntimeError("Nenhuma parte foi gerada pelo ffmpeg.")

    print(f"{len(chunks)} parte(s) gerada(s).")
    return chunks


# =========================
# TRANSCRIÇÃO
# =========================

def transcribe_file(client: OpenAI, audio_path: Path) -> str:
    print(f"Transcrevendo: {audio_path.name}")
    with open(audio_path, "rb") as audio_file:
        transcription = client.audio.transcriptions.create(
            model=transcribe_model(),
            file=audio_file,
            prompt=montar_prompt_transcricao(),
        )
    return transcription.text.strip()


# Às vezes o modelo "engasga" e repete o mesmo trecho várias vezes seguidas (já se viu
# ~1 min de fala copiado 8x numa parte de 6 min, e a parte ainda saiu cortada no meio da
# palavra — o laço gastou o teto de saída e o resto da fala se perdeu).
# Regra: achou laço → transcreve a parte de novo UMA vez, em duas metades cortadas no
# silêncio (áudio mais curto engasga menos e cabe no teto de saída). Se ainda vier com laço,
# só apaga cópias se o texto não cabe na duração do áudio (aí é o modelo, não a fala);
# senão deixa tudo e marca "possível repetição". Nunca calado, e fala real nunca some.

def split_in_half(audio_path: Path) -> list[Path]:
    """Corta o áudio em duas metades, na pausa mais perto do meio. [] se não der."""
    duration = audio_duration_seconds(audio_path)
    if not duration:
        return []
    middle = duration / 2
    silences = detect_silences(audio_path, silence_threshold_db(audio_path))
    near = [(start + end) / 2 for start, end in silences
            if abs((start + end) / 2 - middle) <= CUT_SEARCH_WINDOW]
    point = min(near, key=lambda m: abs(m - middle)) if near else middle
    if not duration * 0.25 <= point <= duration * 0.75:  # pausa perto da ponta daria uma "metade" minúscula
        point = middle

    folder = TEMP_DIR / f"{safe_stem(audio_path)}_metades"
    shutil.rmtree(folder, ignore_errors=True)  # sobra de uma rodada que caiu não pode virar metade
    folder.mkdir(parents=True, exist_ok=True)
    pattern = folder / f"{safe_stem(audio_path)}_metade_%d.m4a"
    command = [
        "ffmpeg", "-y", "-i", str(audio_path),
        "-f", "segment", "-segment_times", f"{point:.3f}",
        "-reset_timestamps", "1", *segment_codec_args(audio_path), str(pattern),
    ]
    try:
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return []
    halves = sorted(folder.glob("*.m4a"))
    return halves if len(halves) == 2 else []


def transcribe_part(client: OpenAI, audio_path: Path) -> str:
    """transcribe_file + vigia de laço: nova tentativa em metades; se persistir, resolve_loops."""
    text = transcribe_file(client, audio_path)
    loop = find_loop(text)
    if not loop:
        return text

    print(f"⚠️  A transcrição de {audio_path.name} saiu com um trecho repetido "
          f"{loop['copies']}x seguidas. Tentando de novo em duas metades...")
    halves = split_in_half(audio_path)
    try:
        if halves:
            text = " ".join(transcribe_file(client, half) for half in halves)
        else:
            print("Não deu pra cortar em duas metades — tentando a mesma parte de novo.")
            text = transcribe_file(client, audio_path)
    except Exception as error:  # a nova tentativa falhou: fica com o primeiro texto, não perde nada
        print(f"⚠️  A nova tentativa falhou ({safe_error(error)}); fico com a primeira transcrição.")
    finally:
        if halves:
            shutil.rmtree(halves[0].parent, ignore_errors=True)

    if not find_loop(text):
        print("✓ A nova tentativa saiu sem repetição.")
        return text
    text, loops, removed = resolve_loops(text, audio_duration_seconds(audio_path))
    if removed:
        for found in loops:
            print(f"⚠️  Ainda veio repetido e o texto não cabia no áudio: trecho repetido removido: "
                  f"{found['copies'] - 1} cópias. O aviso fica marcado no texto salvo.")
    else:
        print(f"⚠️  Ainda veio um trecho {loops[0]['copies']}x seguidas, mas o texto cabe no áudio "
              f"(pode ser fala repetida de propósito): nada removido, só marcado no texto.")
    return text


def transcribe_audio(client: OpenAI, audio_path: Path) -> str:
    size = file_size_mb(audio_path)
    duration = audio_duration_seconds(audio_path)

    print("\n============================================================")
    print("TRANSCRIÇÃO")
    print("============================================================")
    print(f"Arquivo: {audio_path.name}")
    print(f"Tamanho: {size:.2f} MB")
    if duration:
        print(f"Duração: {int(duration // 60):02d}:{int(duration % 60):02d}")
    print(f"Modelo: {transcribe_model()}")
    print("============================================================\n")

    # Fatia se passar do limite de DURAÇÃO do modelo (o modelo trunca áudio longo) OU se o
    # arquivo for grande demais pro upload. Sem duração legível, só o tamanho decide.
    needs_split = duration > CHUNK_SECONDS or size > MAX_FILE_MB

    if not needs_split:
        return transcribe_part(client, audio_path)

    chunks = split_audio(audio_path)
    transcript_parts = []

    for index, chunk in enumerate(chunks, start=1):
        print(f"\nParte {index}/{len(chunks)}")
        transcript_parts.append(transcribe_part(client, chunk))

    return "\n\n".join(transcript_parts)


# =========================
# CONVERSA EM GRUPO (DIARIZAÇÃO)
# =========================

# As duas frases do caminho de locutores moram aqui porque são ditas em DOIS lugares —
# na tela, na hora da escolha, e no Markdown salvo, depois. Texto duplicado é como um
# dos dois envelhece calado.
SPEAKER_PATH_INFERRED = "sem número declarado: vou INFERIR quantas pessoas falam."
SPEAKER_PATH_DECLARED = "{count} pessoas declaradas: isso vira restrição DURA."


def describe_speaker_path(speaker_count: int | None) -> str:
    """A frase única do caminho escolhido — tela e arquivo dizem o mesmo."""
    if speaker_count is None:
        return SPEAKER_PATH_INFERRED
    return SPEAKER_PATH_DECLARED.format(count=speaker_count)


def ask_speaker_count() -> int | None:
    """Pergunta quantas pessoas falam no áudio, opcional (ENTER pula).

    Número informado vira restrição dura (``speakers_expected``); ``None``
    (ENTER, "não sei") vira o limite flexível (``speaker_options``). Recusa e
    repergunta pra 0, 1 ou texto — grupo com um locutor só é resultado inútil
    que se parece com sucesso.
    """
    while True:
        flush_input_buffer()
        answer = input(
            "\nQuantas pessoas falam neste áudio? [ENTER = não sei, eu infiro]: "
        ).strip()

        # 🔴 Os dois caminhos ECOAM a escolha. Sem eco, o ENTER parece não ter feito
        #    nada (a tela só pula uma linha e a rede fica quieta), a pessoa digita o
        #    número de novo — e ele vai pro vazio, porque a função já retornou.
        #    Aí ninguém sabe em que condição a transcrição rodou.
        if answer == "":
            print(f"   → {SPEAKER_PATH_INFERRED}")
            return None

        if answer.isdigit() and int(answer) >= 2:
            count = int(answer)
            print(f"   → {SPEAKER_PATH_DECLARED.format(count=count)}")
            return count

        print(f'Não entendi "{answer}". Informe um número de 2 ou mais, ou ENTER.')


def diarize_audio(audio_path: Path) -> tuple[diarizar.DiarizationResult, int | None]:
    """Transcreve um arquivo inteiro com locutores, sem passar pelo caminho individual.

    Devolve TAMBÉM o caminho de locutores escolhido, pra quem salva registrar em
    que condição a transcrição rodou.
    """
    print("\n============================================================")
    print("TRANSCRIÇÃO — CONVERSA EM GRUPO")
    print("============================================================")
    print(f"Arquivo: {audio_path.name}")
    print("Diarização: AssemblyAI · arquivo inteiro · um job")
    print("============================================================\n")

    api_key = diarizar.read_api_key()
    if api_key is None:
        raise diarizar.DiarizationError(
            f"diarização indisponível: {diarizar.key_problem() or 'chave não configurada'}"
        )

    config = diarizar.load_config()
    http = diarizar.load_http_dependency()
    client = diarizar.AssemblyAIDiarizer(config, api_key, http)

    speaker_count = ask_speaker_count()
    # 🔴 Upload e espera não imprimem nada por minutos: sem este aviso, a tela parada
    #    é indistinguível de travado.
    print("\nEnviando o áudio e aguardando o provedor…")
    print("   (upload + processamento; pode levar alguns minutos, sem mais avisos)")
    result = client.transcribe(audio_path, speaker_count=speaker_count)
    print(f"✅ transcrição recebida · {describe_speaker_path(speaker_count)}")
    return result, speaker_count


# =========================
# SAÍDA
# =========================

def get_unique_output_path(audio_path: Path) -> Path:
    base_output = TRANSCRIPTS_DIR / f"{audio_path.stem}_transcricao.md"
    if not base_output.exists():
        return base_output
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return TRANSCRIPTS_DIR / f"{audio_path.stem}_transcricao_{timestamp}.md"


def save_diarized_markdown(
    audio_path: Path,
    result: diarizar.DiarizationResult,
    speaker_count: int | None = None,
) -> Path:
    """Salva o literal e os blocos de locutor no mesmo Markdown da nota.

    Grava também o CAMINHO DE LOCUTORES no arquivo: o eco na tela resolve o momento
    da escolha; só o arquivo responde depois "em que condição isto rodou?".
    """
    output_path = get_unique_output_path(audio_path)
    rodape = f"\n\n---\n\n*Locutores · {describe_speaker_path(speaker_count)}*\n"
    output_path.write_text(
        diarizar.render_markdown(audio_path, result) + rodape,
        encoding="utf-8",
    )
    return output_path


def save_markdown(audio_path: Path, transcript: str) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    output_path = get_unique_output_path(audio_path)

    # dois espaços no fim = quebra de linha "hard" do Markdown (metadados empilhados).
    markdown = (
        f"# Transcrição — {audio_path.stem}\n\n"
        f"**Data de processamento:** {timestamp}  \n"
        f"**Arquivo original:** {audio_path.name}  \n"
        f"**Modelo:** {transcribe_model()}\n\n"
        f"---\n\n"
        f"{transcript}\n"
    )

    output_path.write_text(markdown, encoding="utf-8")
    return output_path


def move_audio_to_processed(audio_path: Path):
    destination = PROCESSADOS_DIR / audio_path.name
    if destination.exists():
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = PROCESSADOS_DIR / f"{audio_path.stem}_{timestamp}{audio_path.suffix}"
    shutil.move(str(audio_path), str(destination))
    return destination


def clean_temp(audio_path: Path):
    chunk_folder = TEMP_DIR / safe_stem(audio_path)
    if chunk_folder.exists():
        shutil.rmtree(chunk_folder)


def copy_to_clipboard(text: str):
    """Copia pro clipboard conforme o SO (best-effort). macOS: pbcopy; Windows: clip;
    Linux: wl-copy (Wayland) ou xclip/xsel (X11). Se nada existir, só avisa."""
    if SYSTEM == "Darwin":
        candidates = [["pbcopy"]]
    elif SYSTEM == "Windows":
        candidates = [["clip"]]
    else:
        candidates = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]

    for cmd in candidates:
        if not shutil.which(cmd[0]):
            continue
        try:
            if SYSTEM == "Windows":
                # clip.exe lê na página de código do console e estraga acento; em UTF-16
                # com BOM ele entende Unicode.
                subprocess.run(cmd, input=("﻿" + text).encode("utf-16-le"), check=True)
            else:
                subprocess.run(cmd, input=text.encode("utf-8"), check=True, timeout=10)
            print("\nTexto copiado para a área de transferência.")
            return
        except Exception:
            continue

    print("\n(Clipboard automático indisponível neste sistema — o texto está acima e salvo no .md.)")
    if SYSTEM not in ("Darwin", "Windows"):
        print("Dica: instale wl-clipboard (Wayland) ou xclip/xsel (X11) pra copiar automático.")


def print_transcript(transcript: str):
    print("\n\n============================================================")
    print("RESULTADO DA TRANSCRIÇÃO")
    print("============================================================\n")
    print(transcript)
    print("\n============================================================")
    copy_to_clipboard(transcript)


def process_single_audio(
    client: OpenAI,
    audio_path: Path,
    show_transcript: bool = True,
    offer_format: bool = True,
    mode: str = MODE_INDIVIDUAL,
) -> ProcessOutcome:
    transformation_status = TRANSFORMATION_NOT_OFFERED
    try:
        if mode == MODE_INDIVIDUAL:
            transcript = transcribe_audio(client, audio_path)
            transformation_input = transcript
            output_path = save_markdown(audio_path, transcript)
        elif mode == MODE_GROUP:
            # A diarização já devolve o literal e as falas por locutor. A versão COM
            # locutores é a que segue pra transformação, pra ela não apagar quem disse o quê.
            diarization, speaker_count = diarize_audio(audio_path)
            transformation_input = diarizar.render_markdown(audio_path, diarization)
            output_path = save_diarized_markdown(audio_path, diarization, speaker_count)
        else:
            raise ValueError(f"modo de transcrição desconhecido: {mode}")

        if show_transcript:
            print_transcript(transformation_input)

        move_audio_to_processed(audio_path)
        clean_temp(audio_path)

        print(f"\nTranscrição salva em: {output_path}")
        print(f"Áudio movido para: {PROCESSADOS_DIR}")
        print("\nProcesso concluído.")

        # Transformação: só depois de tudo acima estar garantido. Falha aqui não custa
        # a transcrição, que já está salva, copiada e com o áudio arquivado.
        if offer_format:
            transformation_status = offer_formatting(client, transformation_input, output_path)
        return ProcessOutcome(
            success=True,
            mode=mode,
            transformation=transformation_status,
        )

    except Exception as error:
        detalhe = safe_error(error)  # nunca o corpo bruto da API: pode ecoar chave
        print(f"\nErro durante a transcrição: {detalhe}")
        print("\nO áudio não foi movido para processados.")
        print(f"Arquivo preservado em: {audio_path}")
        return ProcessOutcome(
            success=False,
            mode=mode,
            transformation=TRANSFORMATION_ERROR,
            error=detalhe,
        )


# =========================
# TRANSFORMAÇÃO — Documentar / Comunicar
# =========================
# A transformação é TRANSPORTE, NÃO AUTORIA: muda a apresentação do que a pessoa disse
# pra caber num destino; não muda o conteúdo. Por isso:
#  1. o clipboard É a entrega (o CLI existe pra colar em outro lugar), então o texto
#     transformado toma o lugar do literal no clipboard — e isso é dito em voz alta;
#  2. o literal continua no .md, intacto, e o transformado é ANEXADO embaixo — um arquivo
#     por gravação, o literal sempre em cima;
#  3. toda retransformação parte do LITERAL, nunca do transformado anterior (transformar
#     o transformado acumula perda a cada volta).
#
# Por que o prompt é assim:
#  - um molde aberto ("saudação, corpo, despedida") convida o modelo a inventar;
#  - um prompt que manda aplicar um formato E decidir não aplicá-lo sai híbrido;
#  - um "portão" que decide antes se a fala tem substância pode dizer NÃO a uma fala
#    longa e concreta, e o programa culpa a fala por uma falha do próprio julgamento.
#  Então: uma chamada só, que sempre escreve; quem julga o resultado é a pessoa, e ela
#  tem o retransformar pra corrigir.

FORMAT_MODEL = "gpt-5.4-mini"  # padrão da transformação


def format_model() -> str:
    """Modelo de transformação: VOICENOTE_FORMAT_MODEL, ou o padrão FORMAT_MODEL."""
    return (os.getenv("VOICENOTE_FORMAT_MODEL") or "").strip() or FORMAT_MODEL

# Limite da instrução do retransformar (a pessoa já viu o resultado que está corrigindo).
INSTRUCTION_MAX_CHARS = 240

# Teto de RETRANSFORMAÇÕES por transcrição (não conta a primeira). Ao chegar aqui o
# programa ANUNCIA — não some com a opção calado, que vira bug com cara de fim.
MAX_RETRANSFORMACOES = 3

FORMAT_FRAME = """You rewrite a speech transcript. You never invent.

RULES — these override everything below:
- Use only what is in the transcript. Never add facts, names, numbers, dates or conclusions.
- Keep proper nouns, technical terms and foreign words exactly as spoken.
- Write in the SAME language as the transcript.
- If the transcript contains speaker labels, preserve them and keep each point
  attributed to the speaker who said it. Never merge speakers or erase labels.
- Never supply boilerplate the person did not speak: greetings, sign-offs, salutations
  or closing formulas. Never invent a recipient or channel the person did not name.
- Output only the resulting text: no preamble, no explanation, no code fences, no "here is".
- Plain text only: never use **bold**, # headings or any other markdown formatting.

ISOLATE BEFORE YOU WRITE — a real recording mixes two layers, and you decide this
before producing a single word of output:
- SCAFFOLDING: the speaker thinking aloud about the recording itself — testing the
  microphone or device, "só uma anotação", "vamos lá", any commentary on the
  recording setup rather than on the actual content. This layer is discarded
  entirely; none of it reaches the output.
- PAYLOAD: the actual message or content the speaker means to deliver. This layer
  goes through IN FULL. Isolating is not summarizing: a requirement, name or detail
  inside the payload is never shortened, softened or dropped to make it fit anywhere.

READ THE TRANSCRIPT FOR THE CUES IT ALREADY CARRIES — do not ask again for what it
already tells you:
- emphasis the speaker marked ("this is very important", "don't forget", "the main
  point is") earns a highlighted position in the output, not a footnote, and survives
  in full even where that pushes past a size budget stated below;
- anything the speaker explicitly asked not to be forgotten must survive into the output.

WRITE TO THE PERSON, NOT ABOUT THEM — when the speaker names a recipient ("send this
to Ana", "manda pro grupo"), the output speaks directly to that recipient: first
person for the speaker, second person for the recipient. Never narrate about sending
them something instead of just writing it to them. THE AGREEMENT IS COMPLETE, NOT ONLY
THE PRONOUN: the speaker was dictating, so part of the transcript refers to the
recipient in the third person ("ele", "dele") rather than talking to them directly —
when that recipient becomes "você", everything that referred to them travels with it as
one unit. A possessive built on the third person ("os amigos DELE" -> "os seus amigos")
and a verb conjugated for a third party ("ele lembra" -> "você lembra") convert together
with the pronoun; swapping the pronoun and leaving a stray third-person possessive or
conjugation behind is a half-finished conversion, not a done one. This never licenses a
greeting, sign-off, salutation or a recipient the speaker never named — that prohibition
stands in full for everything the speaker did not say.

TASK:
Transformation path: {pista}
{bloco}

USER INSTRUCTION (from a previous round of retransformar; follow exactly; may be empty):
{instrucao}

TRANSCRIPT:
{transcricao}
"""

# (id do menu, pista, instrução interna ao modelo)
TRANSFORMATION_PATHS = [
    (
        "1",
        "Documentar",
        "Organize this as meeting-notes-style documentation (an \"ata\"): the literal content "
        "is preserved elsewhere already, so this is the first-page summary of it, built from "
        "these angles, EACH ONLY WHEN IT IS ACTUALLY PRESENT:\n"
        "- the main themes — the SUBJECTS covered, as short noun phrases. ⚠️ NOT "
        "restatements of the decisions or of the important points: those have "
        "their own sections below. If a line here would repeat one from another "
        "section, it belongs THERE, not here;\n"
        "- who pointed out what, ATTRIBUTED BY SPEAKER — only usable when the transcript "
        "carries speaker labels (e.g. **Locutor A**, **Locutor B**). Individual speech has "
        "no \"who said what\": it only has \"what was said\". WITHOUT speaker labels in the "
        "input, NEVER invent attribution — no fabricated \"Locutor A\", no \"the speaker\", "
        "no \"the author\": this angle simply does not exist for that transcript;\n"
        "- what was actually decided;\n"
        # ⚠️ Evite idiom em inglês aqui ("called out"): o modelo traduz pela metade
        #    quando a saída é em outra língua, e o vazamento parece texto, não erro.
        "- what the speaker explicitly marked as important;\n"
        "- what was left open.\n"
        "🔴 THE SECTIONS ARE MUTUALLY EXCLUSIVE: each point appears in EXACTLY ONE "
        "of them. Themes say what was talked about; decided says what will be done; "
        "important says what the speaker flagged; open says what has no answer yet. "
        "The same sentence rewritten under two headings is noise, not thoroughness.\n"
        "A heading with nothing behind it does not appear at all — never write \"Decisions: "
        "none\" or an empty section as a placeholder; an angle with no content is simply "
        "absent from the output. Keep the complete meaning and do not invent missing "
        "sections, speakers or facts.",
    ),
    (
        "2",
        "Comunicar",
        # ⚠️ O andaime (teste de microfone, "vamos lá") nem sempre vem num bloco separado
        #    no começo: às vezes ENTRA na mesma frase da mensagem. O modelo não corta no
        #    meio de uma frase sem ser mandado — por isso o exemplo abaixo.
        "FIRST decide what here IS the message, then write only that.\n"
        "The recording is someone thinking out loud, and around the message there is "
        "SCAFFOLDING: testing the microphone, \"first test here\", \"so this is the "
        "recording test\", \"let\'s go\", naming what they are about to do. ⚠️ The "
        "scaffolding is often NOT a separate block at the start — it runs INTO the "
        "payload inside a SINGLE SENTENCE: \"first test, I am going to separate the "
        "sample TO SEND A MESSAGE TO ANA, remind her to...\". Cut mid-sentence when "
        "that happens: everything before the real content goes, even when one sentence "
        "carries both. A speech tic opening the recording (\"Beleza\", \"Boa\", "
        "\"Então\") is scaffolding, never the opening of a message.\n"
        # ⚠️ Com fala longa e SEM destinatário dito, o modelo tendia a devolver a fala
        #    quase literal. O objetivo (mandar a alguém) não está no áudio: está na
        #    escolha da pista. Os três parágrafos abaixo dizem isso.
        "CHOOSING THIS PATH IS THE PURPOSE: the person picked Comunicar because this "
        "text is going to someone else, even when the recording never says so — no "
        "recipient named, no channel, no \"send this to\". Do not wait for the transcript "
        "to state that goal. Returning the transcript without doing the needed work "
        "is a failed transformation WHEN it contains hesitation, repetition, or an "
        "order that hides the point. If the speech is already ready to send, making "
        "few changes is the right choice.\n"
        "LEAD WITH THE POINT: find what the speech itself marks as its conclusion, "
        "recommendation or main takeaway — often near the END, after \"então\", \"então "
        "eu diria\", \"o importante é\", \"resumindo\", or the plan the speech arrives at "
        "— and bring it up to the opening of the message (right after the request that "
        "frames it, if there is one), ahead of the details and examples that support "
        "it. Never invent a conclusion the speech does not reach: if there is none, keep "
        "the speaker's order.\n"
        "CLEAN THE SPEECH, KEEP THE VOICE: remove hesitations and fillers (\"né?\", "
        "\"tipo\", \"porque assim\", \"na prática\" as a restart), false starts, the same "
        "idea said twice in slightly different words (keep one), and a closing that only "
        "repeats what was already said. Everything else stays in the speaker's OWN words, "
        "register and examples: informal stays informal, their expressions stay. Do not "
        "paraphrase into formal or corporate language and do not summarize away an "
        "example or a step — this is an edit of the speaker's text, not a rewrite.\n"
        "Then write the message ITSELF — not a description of it, not a summary of what "
        "they intend to send. If they named a recipient, you ARE writing to that person, "
        "clear and direct and ready to paste. When nobody is named, it is still a message "
        "to another person: keep addressing them the way the speech already does, and "
        "add no name. Do not invent a recipient, channel, "
        "greeting or sign-off.\n"
        "SIZE BUDGET: aim for up to 500 characters, pulling toward that ceiling — under 150 "
        "is a normal-sized message, 150-500 is a long message, past 500 is a wall of text. "
        "Never cut a requirement the speaker marked as important to fit this budget: what "
        "shrinks to make room is the scaffolding and the speech\'s own verbosity, never a "
        "marked requirement. If it cannot fit without losing one, deliver it at whatever "
        "length that takes and say so, inside the output itself, that it went over budget. "
        "Do not pad a short message with filler just to reach the budget.",
    ),
]


# Inferir e escrever usam a MESMA chamada: o automático recebe as duas pistas e escolhe
# pela transcrição original, sem classificador extra nem pista fixa por padrão.
AUTO_TRANSFORMATION_PATH = (
    "auto",
    "Pista da transcrição",
    "Infer exactly ONE transformation path from the ORIGINAL TRANSCRIPT below, "
    "then transform it in this same response. Read the speaker's intended use, "
    "not just isolated keywords or the presence of speaker labels.\n"
    "Choose Documentar when the intent is to record or organize notes, themes, "
    "decisions or open questions. Choose Comunicar when the intent is to deliver "
    "a message to someone or prepare text to share. An explicitly stated purpose "
    "takes precedence over the subject being discussed. If the purpose is implicit, "
    "use the best-supported intent in the transcript; neither path is a fixed default.\n"
    "Apply ONLY the chosen path's instructions below: Documentar does not inherit "
    "Comunicar's size budget. Keep following the shared rules above and any "
    "accumulated user corrections below. Do not ask a question or output the "
    "path name or reasoning; output only the transformed text.\n\n"
    + "\n\n".join(f"PATH {label}:\n{bloco}" for _, label, bloco in TRANSFORMATION_PATHS),
)


def choose_transformation_path() -> tuple | None:
    """ENTER infere a pista; 1/2 escolhem explicitamente; s mantém só o literal."""
    print("\n------------------------------------------------------------")
    print("COMO LEVAR ESSE TEXTO ADIANTE?")
    print("------------------------------------------------------------")
    for key, label, _ in TRANSFORMATION_PATHS:
        print(f"  {key}. {label}")
    print("  ENTER. transformar lendo a pista da transcrição")
    print("  s. sair, ficar só com a transcrição")

    while True:
        flush_input_buffer()
        answer = input("\nPista: ").strip()

        # 🔴 Os três caminhos ECOAM. O ENTER aqui significa o OPOSTO do portão anterior
        #    ("não transformar" lá, "transformar inferindo" aqui) — são perguntas
        #    diferentes, mas inversão sem eco é armadilha: a pessoa aprende o reflexo
        #    num portão e ele faz o contrário no outro.
        if answer == "":
            print("   → sem escolher: vou INFERIR a pista pelo conteúdo.")
            return AUTO_TRANSFORMATION_PATH
        if answer.lower() == "s":
            print("   → saindo: fica só a transcrição literal.")
            return None

        for item in TRANSFORMATION_PATHS:
            if answer == item[0]:
                print(f"   → {item[1]}, escolhido por você.")
                return item

        print(f'Não entendi "{answer}". Escolha ENTER, 1, 2 ou s.')


def ask_transformation_instruction() -> str:
    """Pergunta se retransforma; ENTER (vazio) significa 'está bom, não retransformar'."""
    while True:
        flush_input_buffer()
        instruction = input(
            "\nRetransformar com uma instrução?  [ENTER = está bom]\n"
            f"Instrução (até {INSTRUCTION_MAX_CHARS} caracteres): "
        )
        if len(instruction) <= INSTRUCTION_MAX_CHARS:
            return instruction
        print(
            f"A instrução passou de {INSTRUCTION_MAX_CHARS} caracteres. "
            "Encurte e tente novamente."
        )


def _ask(client: OpenAI, prompt: str) -> str:
    response = client.chat.completions.create(
        model=format_model(),
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,  # aqui fidelidade vale mais que variedade
    )
    return (response.choices[0].message.content or "").strip()


def format_transcript(client: OpenAI, transcript: str, pista: tuple, instrucao: str) -> str:
    """Transforma a transcrição ORIGINAL uma vez. Sem portão: sempre escreve.

    ``instrucao`` vem vazia na primeira volta e carrega as correções da pessoa a
    partir da segunda. No modo automático, o mesmo prompt infere a pista e escreve.
    """
    _, label, bloco = pista
    print(f"\nTransformando para: {label}...")

    return _ask(
        client,
        FORMAT_FRAME.format(
            bloco=bloco,
            pista=label,
            instrucao=instrucao,
            transcricao=transcript,
        ),
    )


def append_formatted(output_path: Path, label: str, texto: str):
    """Anexa embaixo do literal, no MESMO arquivo. O literal fica em cima, sempre.

    O título diz o que o bloco É ("TEXTO TRANSFORMADO"); a pista vira subtítulo,
    porque o mesmo arquivo pode ter mais de uma transformação.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    bloco = (f"\n\n---\n\n## TEXTO TRANSFORMADO\n\n"
             f"*{label} · {timestamp} · modelo {format_model()}*\n\n{texto}\n")
    with open(output_path, "a", encoding="utf-8") as arquivo:
        arquivo.write(bloco)


def _instrucoes_acumuladas(instrucoes: list[str]) -> str:
    """Junta as instruções das voltas anteriores, numeradas e em ordem.

    ⚠️ Numerar não é enfeite: sem ordem explícita o modelo trata as instruções
    como um bloco só e a mais recente perde pra mais longa. A ordem diz qual
    vence quando duas se contradizem.
    """
    if not instrucoes:
        return ""
    if len(instrucoes) == 1:
        return instrucoes[0]
    linhas = "\n".join(f"{i}. {texto}" for i, texto in enumerate(instrucoes, 1))
    return ("Todas as instruções abaixo valem AO MESMO TEMPO e são cumulativas. "
            "Em caso de conflito, a de número maior vence — ela é a correção mais "
            "recente do que a pessoa viu na tela.\n" + linhas)


# As frases do portão 1 moram aqui porque são ditas na tela e conferidas no teste.
# ⚠️ O ENTER significa COISAS OPOSTAS nos dois portões — "não transformar" aqui,
# "transformar automático" no seguinte. A defesa contra a confusão é uma só: cada
# portão DIZ o que fez.
GATE1_TRANSFORMAR = "vou transformar. Agora escolha a pista."
GATE1_FICAR = "fica só a transcrição literal, sem transformar."


def ask_transform_or_keep() -> bool:
    """Portão 1: transformar, ou ficar só com a transcrição?

    🔴 ENTER aqui é **não transformar**, ao contrário do portão seguinte. Por isso
    os dois caminhos ecoam.
    """
    while True:
        flush_input_buffer()
        resposta = input(
            "\nTransformar esta transcrição?"
            "\n  t. sim, escolher o que fazer com ela"
            "\n  ENTER. não, ficar só com a transcrição literal"
            "\nEscolha [ENTER]: "
        ).strip().lower()

        if resposta == "":
            print(f"   → {GATE1_FICAR}")
            return False
        if resposta == "t":
            print(f"   → {GATE1_TRANSFORMAR}")
            return True
        print(f'Não entendi "{resposta}". Digite `t` para transformar, ou ENTER para ficar só com a transcrição.')


def offer_formatting(client: OpenAI, transcript: str, output_path: Path) -> str:
    """Oferece a transformação, com o laço de retransformar, e devolve o que aconteceu.

    `s` na pista, resultado vazio, resultado igual ao literal e falha do provedor
    encerram sem nova tentativa automática. Dentro do laço, quem encerra é a própria
    pessoa: ENTER no retransformar aceita o resultado que está na tela. Ao chegar no
    teto de `MAX_RETRANSFORMACOES`, quem encerra é o programa — anunciando.
    """
    # Portão 1: decidir SE transforma, antes de decidir COMO.
    if not ask_transform_or_keep():
        return TRANSFORMATION_SKIPPED

    # Portão 2: qual pista — e aqui ENTER significa "infira você".
    pista = choose_transformation_path()
    if pista is None:
        return TRANSFORMATION_SKIPPED

    _, label, _ = pista
    # 🔴 LISTA, não string: cada volta precisa levar TODAS as correções anteriores.
    #    Mandando só a nova, a pessoa não está refinando — está trocando, e o que ela
    #    já tinha corrigido volta. O texto-fonte fica original; as instruções ACUMULAM.
    instrucoes: list[str] = []
    retransformacoes = 0

    while True:
        try:
            # 🔴 SEMPRE sobre `transcript`, a transcrição original — nunca sobre o
            # resultado de uma volta anterior.
            formatado = format_transcript(client, transcript, pista,
                                          _instrucoes_acumuladas(instrucoes))
        except Exception as error:
            print(f"\nNão consegui transformar: {safe_error(error)}")
            print("A transcrição literal continua salva e intacta.")
            return TRANSFORMATION_ERROR

        if not formatado:
            print(
                "\nA transformação devolveu vazio; a transcrição literal continua salva e intacta."
            )
            return TRANSFORMATION_SHORT

        if formatado.strip() == transcript.strip():
            print("\nA transformação não mudou o texto.")
            print(
                "A transcrição literal continua salva e intacta; nenhum bloco repetido foi anexado."
            )
            return TRANSFORMATION_NOOP

        print("\n============================================================")
        print("TEXTO TRANSFORMADO")
        print("============================================================\n")
        print(formatado)
        print("\n============================================================")

        if retransformacoes >= MAX_RETRANSFORMACOES:
            print(f"\nChegou ao teto de {MAX_RETRANSFORMACOES} retransformações para esta nota.")
            print("Fica esta versão. A transcrição literal continua intacta em:")
            print(f"  {output_path}")
            print("Pra tentar outro ajuste, comece uma nova transformação a partir do literal salvo aí.")
            break

        instrucao = ask_transformation_instruction()
        if instrucao == "":
            break
        instrucoes.append(instrucao)   # soma, não substitui
        retransformacoes += 1

    # ⭐ Só a versão aceita entra no arquivo — uma vez, depois do laço, nunca uma vez
    # por tentativa (o arquivo é da pessoa, não rascunho do programa).
    try:
        append_formatted(output_path, label, formatado)
    except Exception as error:
        print(f"\nNão consegui salvar a transformação: {safe_error(error)}")
        print("A transcrição literal continua salva e intacta.")
        return TRANSFORMATION_ERROR

    print(f"Anexado ao arquivo: {output_path.name}")

    copy_to_clipboard(formatado)
    print("(o clipboard agora tem o texto transformado; o literal continua no .md)")
    return TRANSFORMATION_APPLIED


# =========================
# OPÇÃO 1 — GRAVAR
# =========================

def record_and_transcribe_flow(client: OpenAI):
    mode = choose_transcription_mode()
    audio_device, device_name = choose_audio_device()

    while True:
        # A lista de dispositivos pode mudar em tempo real (no macOS o índice reordena
        # quando um device aparece/some). Antes de CADA gravação, re-acha o device pelo
        # nome pra não gravar da fonte errada (a gravação sairia muda).
        resolved = resolve_audio_device(device_name, audio_device)
        if resolved is None:
            print(f'\n⚠️  O dispositivo "{device_name}" não está mais na lista.')
            print("A lista mudou ou ele foi desconectado. Escolha de novo:")
            audio_device, device_name = choose_audio_device()
        elif resolved != audio_device:
            print(f'\nℹ️  A lista mudou; "{device_name}" agora é [{resolved}]. Ajustado automaticamente.')
            audio_device = resolved

        audio_path = record_audio(audio_device)

        if audio_path is None:
            pass  # o motivo já foi impresso; segue pro menu abaixo
        elif ask_yes_no("\nDeseja transcrever agora? [s/n]: "):
            process_single_audio(client, audio_path, show_transcript=True, mode=mode)
        else:
            print("\nBeleza. O áudio ficou salvo em:")
            print(audio_path)
            print("Você pode transcrever depois pela opção 2 do menu e escolher o modo lá.")

        flush_input_buffer()
        next_action = input(
            "\nO que deseja fazer agora?\n"
            "1. Gravar outro áudio com o mesmo microfone\n"
            "2. Voltar ao menu principal\n"
            "3. Sair\n"
            "Escolha uma opção [1]: "
        ).strip()

        if next_action == "" or next_action == "1":
            continue
        if next_action == "2":
            return
        if next_action == "3":
            print("\nAté a próxima.")
            sys.exit(0)

        print("\nOpção inválida. Voltando ao menu principal.")
        return


# =========================
# OPÇÃO 2 — TRANSCREVER FILA
# =========================

def transcribe_queue_flow(client: OpenAI):
    audio_files = get_audio_files_from_queue()

    if not audio_files:
        print("\nNenhum arquivo de áudio encontrado na fila.")
        print(f"Pasta da fila: {FILA_DIR}")
        print(f"Coloque ali arquivos {' '.join(SUPPORTED_EXTENSIONS)} e escolha esta opção de novo.")
        return

    print("\nArquivos encontrados na fila:\n")
    for index, audio_path in enumerate(audio_files, start=1):
        print(f"{index}. {audio_path.name} ({file_size_mb(audio_path):.2f} MB)")

    print("\nO script vai transcrever todos os arquivos listados.")
    if not ask_yes_no("Deseja continuar? [s/n]: "):
        print("\nOperação cancelada. Voltando ao menu principal.")
        return

    mode = choose_transcription_mode()
    mode_label = next(label for _, label, value in TRANSCRIPTION_MODES if value == mode)

    print(f"\nIniciando transcrição da fila no modo: {mode_label}...")

    total = len(audio_files)
    individual_count = 0
    group_count = 0
    skipped_transformation_count = 0
    error_count = 0
    transformation_error_count = 0

    for index, audio_path in enumerate(audio_files, start=1):
        print("\n============================================================")
        print(f"ARQUIVO {index}/{total}")
        print("============================================================")
        print(f"{audio_path.name}")

        outcome = process_single_audio(
            client,
            audio_path,
            show_transcript=True,
            offer_format=True,
            mode=mode,
        )
        if not isinstance(outcome, ProcessOutcome):
            outcome = ProcessOutcome(bool(outcome), mode)

        if not outcome.success:
            error_count += 1
            continue

        if outcome.mode == MODE_GROUP:
            group_count += 1
        elif outcome.mode == MODE_INDIVIDUAL:
            individual_count += 1

        if outcome.transformation == TRANSFORMATION_SKIPPED:
            skipped_transformation_count += 1
        elif outcome.transformation == TRANSFORMATION_ERROR:
            transformation_error_count += 1

    print("\n============================================================")
    print("RESUMO DA FILA")
    print("============================================================")
    print(f"Arquivos encontrados: {total}")
    print(f"Transcritos com sucesso: {individual_count + group_count}")
    print(f"Processados individuais: {individual_count}")
    print(f"Processados com diarização: {group_count}")
    print(f"Transformação pulada (s): {skipped_transformation_count}")
    print(f"Com erro: {error_count}")
    if transformation_error_count:
        print(f"Erros de transformação: {transformation_error_count}")
    print("============================================================")


# =========================
# MENU
# =========================

def versao_visivel() -> str:
    """Versão + (se for um clone do git) branch e commit — ajuda a reportar problema."""
    linha = f"VoiceNote CLI {VERSAO}"
    try:
        partes = []
        for argumentos in (("--abbrev-ref", "HEAD"), ("--short", "HEAD")):
            result = subprocess.run(
                ["git", "rev-parse", *argumentos],
                cwd=Path(__file__).resolve().parent, capture_output=True, text=True, timeout=2,
            )
            if result.returncode != 0:
                return linha
            partes.append(result.stdout.strip())
        linha += f" · {partes[0]} · {partes[1]}"
    except (OSError, subprocess.SubprocessError):
        pass
    return linha


def show_main_menu():
    print("\n============================================================")
    print("VOICENOTE CLI")
    print(versao_visivel())
    print("============================================================")
    print("1. Gravar novo áudio e transcrever")
    print("2. Transcrever todos os áudios da fila")
    print("3. Listar dispositivos de áudio")
    print("4. Sair")
    print("============================================================")


def _console_seguro():
    """Console com página de código antiga (Windows) não pode derrubar o programa
    por causa de um acento ou emoji: troca o caractere em vez de explodir."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


MIN_PYTHON = (3, 9)


def check_python_version(version_info=None) -> None:
    """Python velho falha mais adiante com erro obscuro; aqui ele vira uma frase clara."""
    version_info = version_info or sys.version_info
    if tuple(version_info[:2]) < MIN_PYTHON:
        print(f"Erro: o VoiceNote CLI precisa de Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} ou mais novo "
              f"(este é o {version_info[0]}.{version_info[1]}).")
        print("Instale um Python mais novo e recrie o .venv (README, seção Instalação).")
        sys.exit(1)


def main():
    check_python_version()
    _console_seguro()
    if sys.argv[1:] in (["--version"], ["-V"], ["--versao"]):
        print(versao_visivel())
        return

    ensure_directories()
    check_ffmpeg()
    check_api_key()

    from openai import OpenAI

    client = OpenAI()

    try:
        while True:
            show_main_menu()
            choice = input("Escolha uma opção [1]: ").strip()

            if choice == "" or choice == "1":
                record_and_transcribe_flow(client)
            elif choice == "2":
                transcribe_queue_flow(client)
            elif choice == "3":
                list_audio_devices()
            elif choice == "4":
                print("\nAté a próxima.")
                break
            else:
                print("\nOpção inválida. Tente novamente.")
    except (KeyboardInterrupt, EOFError):
        print("\n\nInterrompido. Até a próxima.")


if __name__ == "__main__":
    main()
