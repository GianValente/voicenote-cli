# AGENTS.md — guia para agentes de código

VoiceNote CLI: grava (ou lê da fila) um áudio, transcreve, salva `.md`, copia pro clipboard e, opcionalmente, diariza e transforma o texto. Python 3.9+, um processo interativo no terminal, sem servidor.

## Arquitetura

- `voicenote.py` — o programa inteiro: menu (`main`), gravação via ffmpeg por SO (`audio_backend`, `ffmpeg_input_args`, `record_audio`), fatiamento no silêncio (`split_audio`, `plan_cuts`), transcrição (`transcribe_file` → `transcribe_part` com vigia de laço → `transcribe_audio`), conversa em grupo (`diarize_audio`), saída (`save_markdown`, `copy_to_clipboard`), transformação Documentar/Comunicar (`offer_formatting`, `format_transcript`, `_ask`, `FORMAT_FRAME`, `TRANSFORMATION_PATHS`), fila (`transcribe_queue_flow`).
- `diarizar.py` — provedor de diarização (hoje só AssemblyAI): chave (`read_api_key`, `key_problem`, `availability`), config opcional (`load_config`), cliente (`AssemblyAIDiarizer.transcribe`), `.md` com locutores (`render_markdown`). Também roda sozinho.
- `laco.py` — detector puro (sem I/O) de trecho repetido na transcrição.
- `tests/` — pytest, sem rede e sem chave.

## Provedores e como trocar

- **Transcrição + transformação:** SDK `openai`, cliente único criado em `main()` (`OpenAI()`), então uma base só pras duas.
  - `OPENAI_BASE_URL` (lida pelo SDK) → servidor compatível com a API da OpenAI (`/v1/audio/transcriptions` com `prompt`/`temperature`, `/v1/chat/completions`). Os testes cobrem só a configuração (dublês), não um servidor real.
  - `VOICENOTE_TRANSCRIBE_MODEL` / `VOICENOTE_FORMAT_MODEL` → nome dos modelos (funções `transcribe_model()` / `format_model()`; padrões `MODEL` e `FORMAT_MODEL`).
  - `OPENAI_API_KEY` é exigida por `check_api_key()` mesmo com servidor local (qualquer valor serve se o servidor ignorar).
  - Transcrição e transformação em bases diferentes: hoje não existe; exigiria um segundo cliente passado a `offer_formatting`.
- **Diarização:** implemente uma classe com `transcribe(audio_path, speaker_count=None) -> diarizar.DiarizationResult(text, utterances)`, `utterances` = lista de `{"speaker", "start", "end", "text"}` com tempos em ms. Em `voicenote.diarize_audio()` troque a checagem da chave AssemblyAI, `load_config()`, a dependência HTTP e a criação do cliente; ajuste `diarizar.availability()` (decide se "Conversa em grupo" aparece) e os textos que citam AssemblyAI (tela e `diarizar.render_markdown()`). O diarizador devolve também o texto: ele substitui a transcrição no modo grupo.
- Chaves por variável de ambiente (`OPENAI_API_KEY`, `ASSEMBLYAI_API_KEY`; esta também em `~/.assemblyai_api_key` com permissão 600). O código **não** lê `.env`.
- Outras variáveis: `VOICENOTE_HOME` (pasta de dados, padrão `~/.voicenote`), `VOICENOTE_AUDIO_BACKEND` (`avfoundation|pulse|alsa|dshow`).

## Testes

```bash
python -m venv .venv && .venv/bin/python -m pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q tests
```
`tests/conftest.py` isola `VOICENOTE_HOME` numa pasta temporária e remove as chaves do ambiente. Os testes de fatiamento usam o ffmpeg real (pulados se não houver ffmpeg). Toda mudança de comportamento vem com teste; nada de rede nem chave real em teste (use dublês como os de `tests/`).

## Convenções

- Mensagens ao usuário, comentários e testes em **português**. Prompts pro modelo (`FORMAT_FRAME`, pistas) em inglês, de propósito.
- Toda escolha interativa **ecoa** o que fez (`→ ...`); resposta inválida repergunta, nunca vira "não" calado.
- O texto literal nunca é alterado: transformação é anexada embaixo, sempre a partir do literal.
- Erro mostrado ou guardado passa por `safe_error()` / `mask_secrets()` (nunca imprimir chave nem corpo bruto de API).
- `--version` responde antes de qualquer import (topo de `voicenote.py`); não mova imports pesados pra cima dele.
- Versionamento SemVer no `CHANGELOG.md` (MAIOR = usuário tem trabalho; MENOR = recurso; CORREÇÃO = conserto). Dependência nova → `requirements.txt` + aviso no CHANGELOG.

## Nunca commitar

Chaves e arquivos de chave (`.env`, `.openai_api_key`, `.assemblyai_api_key`), áudios (`*.m4a`, `*.wav`…), transcrições (`*_transcricao*.md`, `*_diarizacao*.md`), nada de `~/.voicenote/` (fila, transcripts, processados, temp, `vocabulario.txt`, `diarizacao.toml`), `.venv/`, `.claude/`. O `.gitignore` cobre isso — não o afrouxe.
