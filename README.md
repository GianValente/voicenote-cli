# VoiceNote CLI

> Grave a ideia. Receba o texto. Volte a criar. — a versão **terminal**, grátis e aberta.

## O que é

O **VoiceNote CLI** é um programa de linha de comando: você **grava uma nota de voz no terminal**, ela é **transcrita pela OpenAI** e o **texto volta no próprio terminal** — copiado pra área de transferência e salvo num arquivo `.md`. Pensado pra quem pensa melhor falando: capturar ideia, briefing, bug, ata de reunião ou rascunho de mensagem sem parar pra digitar.

Depois da transcrição, se você quiser, ele ainda:

- **transforma o texto** em duas direções — **Documentar** (vira uma ata organizada) ou **Comunicar** (vira uma mensagem pronta pra mandar a alguém);
- **separa quem falou o quê** numa conversa em grupo (**diarização**, opcional, com uma segunda chave de API).

É **grátis e aberto** (licença GPL v3): roda na **sua máquina** com a **sua própria chave de API**. Você paga só o uso direto ao provedor — sem mensalidade. Veja [Quanto custa](#quanto-custa).

> Prefere não instalar nada? A **versão web** (assinatura) resolve toda a infra pra você: **[voicenote.com.br](https://voicenote.com.br)**.

**Versão atual: 0.3.0.** O que mudou está no [`CHANGELOG.md`](CHANGELOG.md).

---

## Sumário

1. [Requisitos](#requisitos)
2. [Instalação — macOS](#instalação--macos)
3. [Instalação — Linux](#instalação--linux)
4. [Instalação — Windows](#instalação--windows)
5. [Chaves de API](#chaves-de-api)
6. [Primeiro uso](#primeiro-uso)
7. [Comunicar e Documentar](#comunicar-e-documentar)
8. [Diarização (conversa em grupo)](#diarização-conversa-em-grupo)
9. [Quanto custa](#quanto-custa)
10. [Onde ficam os seus dados](#onde-ficam-os-seus-dados)
11. [Compatibilidade — o que foi testado](#compatibilidade--o-que-foi-testado)
12. [Atualizar](#atualizar)
13. [Problemas comuns](#problemas-comuns)
14. [Reportar um problema](#reportar-um-problema)

---

## Requisitos

| O quê | Pra quê | Obrigatório? |
|---|---|---|
| **Python 3.9 ou mais novo** | rodar o programa | sim |
| **ffmpeg** (vem com o `ffprobe`) | gravar, medir e fatiar o áudio | sim |
| **Chave de API da OpenAI** (`OPENAI_API_KEY`) | transcrever e transformar | sim |
| **Chave de API da AssemblyAI** (`ASSEMBLYAI_API_KEY`) | diarização (quem falou o quê) | não |
| **git** | baixar e atualizar o código | recomendado |

Dependências Python (instaladas pelo `requirements.txt`): `openai` e `requests`.

---

## Instalação — macOS

```bash
# 1. Ferramentas (precisa do Homebrew: https://brew.sh)
brew install python ffmpeg git

# 2. Código
git clone https://github.com/GianValente/voicenote-cli.git ~/voicenote-cli
cd ~/voicenote-cli

# 3. Ambiente virtual + dependências
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 4. Conferir
.venv/bin/python voicenote.py --version     # deve dizer: VoiceNote CLI 0.3.0
```

Depois: [defina a chave](#chaves-de-api) e siga pro [primeiro uso](#primeiro-uso).

> **Microfone no macOS:** na primeira gravação o sistema pergunta se o Terminal (ou iTerm, VS Code…) pode usar o microfone. Se você negou sem querer: **Ajustes do Sistema → Privacidade e Segurança → Microfone** e ligue o app do terminal. Sem isso a gravação sai muda.

> **Por que venv e não `pip install` solto:** o pacote `openai` traz partes compiladas específicas da arquitetura da máquina. Instalado no Python global, ele se mistura com o que já estiver lá — e num Mac Apple Silicon que já rodou Python sob Rosetta, o import quebra com `incompatible architecture`. O `.venv` isola o programa disso. Use **sempre** o `.venv/bin/python`.

---

## Instalação — Linux

Exemplo em Debian/Ubuntu (em outras distros, troque o `apt` pelo gerenciador de pacotes dela):

```bash
# 1. Ferramentas
sudo apt update
sudo apt install python3 python3-venv ffmpeg git
# opcional, pra copiar o texto automático pra área de transferência:
sudo apt install wl-clipboard     # Wayland
# ou
sudo apt install xclip            # X11

# 2. Código
git clone https://github.com/GianValente/voicenote-cli.git ~/voicenote-cli
cd ~/voicenote-cli

# 3. Ambiente virtual + dependências
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 4. Conferir
.venv/bin/python voicenote.py --version     # deve dizer: VoiceNote CLI 0.3.0
```

- A gravação usa o **PulseAudio/PipeWire** (`pulse`) por padrão e grava da **entrada padrão do sistema** quando você aperta ENTER na escolha do microfone. Pra escolher outra: `pactl list short sources` mostra os nomes.
- Sem PulseAudio/PipeWire? Use ALSA: `export VOICENOTE_AUDIO_BACKEND=alsa` (e o dispositivo tipo `default` ou `hw:1`).
- Fedora: o `ffmpeg` completo costuma vir do repositório RPM Fusion. Arch: `sudo pacman -S ffmpeg`.

---

## Instalação — Windows

Use o **PowerShell** (menu Iniciar → "PowerShell").

```powershell
# 1. Ferramentas (winget já vem no Windows 10/11)
winget install Python.Python.3.12
winget install Gyan.FFmpeg
winget install Git.Git
```

**Feche e abra o PowerShell de novo** (senão ele não enxerga o que acabou de ser instalado). Então:

```powershell
# 2. Código
git clone https://github.com/GianValente/voicenote-cli.git $HOME\voicenote-cli
cd $HOME\voicenote-cli

# 3. Ambiente virtual + dependências
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 4. Conferir
.venv\Scripts\python voicenote.py --version     # deve dizer: VoiceNote CLI 0.3.0
```

- Se `py` não existir, use `python` no lugar. Se `python` abrir a Microsoft Store, o Python não foi instalado — rode o `winget install Python.Python.3.12` de novo (ou instale pelo python.org marcando **"Add python.exe to PATH"**).
- Não precisa "ativar" o venv: chamando `.venv\Scripts\python` direto, nenhuma política de execução de script do PowerShell atrapalha.
- Microfone: **Configurações → Privacidade e segurança → Microfone** precisa permitir apps da área de trabalho.
- Na gravação, o programa lista os microfones (backend `dshow`) e você escolhe pelo **número**.

---

## Chaves de API

O programa lê as chaves de **variáveis de ambiente**. Nunca cole a chave em chat, print, issue ou documento — e ela **não** vai dentro da pasta do projeto.

### OpenAI (obrigatória)

1. Crie em **platform.openai.com → API keys** (a conta precisa ter crédito/forma de pagamento).
2. Defina a variável `OPENAI_API_KEY`:

**macOS / Linux (bash ou zsh)** — só pra este terminal:
```bash
export OPENAI_API_KEY="cole_sua_chave_aqui"
```
Pra valer sempre, guarde a chave num arquivo protegido e carregue no seu `~/.zshrc` (macOS) ou `~/.bashrc` (Linux):
```bash
# uma vez só: salva a chave sem ela aparecer na tela nem ficar no histórico
printf "Cole a chave da OpenAI e aperte ENTER: "; stty -echo; read K; stty echo; echo
printf "%s" "$K" > ~/.openai_api_key; chmod 600 ~/.openai_api_key; unset K

# e acrescente no fim do ~/.zshrc ou ~/.bashrc:
export OPENAI_API_KEY="$(cat ~/.openai_api_key)"
```
Abra um terminal novo (ou `source ~/.zshrc`) pra valer.

**Windows (PowerShell)** — só pra esta janela:
```powershell
$env:OPENAI_API_KEY="cole_sua_chave_aqui"
```
Pra valer sempre (fica salva no seu usuário do Windows; feche e abra o PowerShell depois):
```powershell
[Environment]::SetEnvironmentVariable("OPENAI_API_KEY", "cole_sua_chave_aqui", "User")
```

### AssemblyAI (opcional — só pra diarização)

1. Crie em **assemblyai.com** (painel → API key).
2. Defina `ASSEMBLYAI_API_KEY` do mesmo jeito que a da OpenAI:

```bash
export ASSEMBLYAI_API_KEY="cole_sua_chave_aqui"          # macOS / Linux
```
```powershell
$env:ASSEMBLYAI_API_KEY="cole_sua_chave_aqui"            # Windows, só esta janela
[Environment]::SetEnvironmentVariable("ASSEMBLYAI_API_KEY", "cole_sua_chave_aqui", "User")   # Windows, sempre
```

Alternativa em macOS/Linux: um arquivo `~/.assemblyai_api_key` só com a chave, com permissão `600` (`chmod 600 ~/.assemblyai_api_key`). A variável de ambiente, se existir, tem prioridade. Sem nenhuma das duas, a diarização simplesmente não aparece — o resto funciona igual.

---

## Primeiro uso

Com a chave definida, de dentro da pasta do projeto:

```bash
.venv/bin/python voicenote.py               # macOS / Linux
```
```powershell
.venv\Scripts\python voicenote.py           # Windows
```

O menu:
```txt
VOICENOTE CLI
VoiceNote CLI 0.3.0 · main · abc1234

1. Gravar novo áudio e transcrever
2. Transcrever todos os áudios da fila
3. Listar dispositivos de áudio
4. Sair
```

**Um teste de 30 segundos:**

1. Aperte **ENTER** (opção 1, gravar).
2. Se a diarização estiver ligada, ele pergunta **"Quem está falando?"** — escolha `1` (Individual). Sem chave da AssemblyAI ele já segue no Individual e avisa.
3. Escolha o microfone (ENTER usa o padrão).
4. Fale alguma coisa. A barrinha mostra o volume; se ficar em "baixo" o tempo todo, o microfone errado está selecionado. **ENTER** encerra.
5. `s` pra transcrever. O texto aparece, vai pra área de transferência e é salvo em `.md`.
6. **"Transformar esta transcrição?"** — ENTER = não, fica só o texto. `t` = sim (veja a próxima seção).

**Já tem arquivos de áudio?** Coloque em `~/.voicenote/fila/` (formatos `.m4a .mp3 .wav .mp4 .mpeg .mpga .webm`) e use a opção 2: ele transcreve todos.

**Áudio longo** (mais de 6 min) é fatiado sozinho — e o corte cai numa **pausa da fala**, não no meio de uma palavra. Se o modelo "engasgar" e repetir um trecho várias vezes (acontece em áudio longo), o programa percebe, tenta de novo em duas metades e, se ainda vier repetido, **avisa no próprio texto**.

**Atalho opcional (macOS/Linux)** — no `~/.zshrc` ou `~/.bashrc`:
```bash
alias voicenote='~/voicenote-cli/.venv/bin/python ~/voicenote-cli/voicenote.py'
```

**Atalho opcional (Windows/PowerShell)** — abra o seu perfil do PowerShell:
```powershell
if (!(Test-Path $PROFILE)) { New-Item -Path $PROFILE -ItemType File -Force }
notepad $PROFILE
```
cole esta linha, salve e abra um PowerShell novo:
```powershell
function voicenote { & "$HOME\voicenote-cli\.venv\Scripts\python.exe" "$HOME\voicenote-cli\voicenote.py" @args }
```
Depois é só digitar `voicenote`. Se o PowerShell reclamar que "a execução de scripts está desabilitada" ao abrir, libere scripts locais só pro seu usuário com `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` — ou pule o atalho e rode o comando completo de cima.

**Vocabulário (opcional):** se o modelo erra sempre um nome próprio ou termo técnico, crie `~/.voicenote/vocabulario.txt` com um termo por linha (a grafia certa). Ele entra como dica na transcrição.

---

## Comunicar e Documentar

Depois da transcrição, se você digitar `t` em "Transformar esta transcrição?", ele pergunta **como levar o texto adiante**:

```txt
1. Documentar
2. Comunicar
ENTER. transformar lendo a pista da transcrição
s. sair, ficar só com a transcrição
```

- **Documentar** — organiza como uma **ata**: temas, o que foi decidido, o que foi marcado como importante, o que ficou em aberto. Em conversa com locutores, diz **quem** apontou o quê. Seção sem conteúdo não aparece.
- **Comunicar** — vira uma **mensagem pronta pra colar**: tira o "testando, testando… vamos lá", tira hesitação e repetição, põe o ponto principal no começo e mantém o seu jeito de falar. Se você disse "manda pra Ana…", ele escreve **para** a Ana, não sobre ela. Mira em até ~500 caracteres, mas nunca corta algo que você marcou como importante.
- **ENTER** — ele lê a transcrição e escolhe sozinho entre as duas.

Regras que valem sempre: **não inventa** fato, nome, número, saudação nem despedida que você não falou; o **texto literal fica intacto** no `.md` e a versão transformada é **anexada embaixo**; a área de transferência passa a ter o texto transformado.

Não gostou do resultado? Ele pergunta **"Retransformar com uma instrução?"** — escreva o ajuste (até 240 caracteres, ex.: `mais curto e sem o último parágrafo`) e ele refaz **a partir do literal**, somando as suas instruções. Até **3 retransformações** por nota; ENTER aceita o que está na tela.

---

## Diarização (conversa em grupo)

**Diarização** = separar **quem falou quando**. Serve pra reunião, entrevista, conversa com mais de uma pessoa.

- Precisa da chave `ASSEMBLYAI_API_KEY` ([como definir](#assemblyai-opcional--só-pra-diarização)). Sem ela, o modo nem aparece.
- Com a chave, ao gravar ou ao processar a fila ele pergunta **"Quem está falando?"** → `2. Conversa em grupo`.
- Ele pergunta **quantas pessoas falam**. Se você sabe o número exato, digite (vira restrição rígida). Se não sabe, ENTER — ele infere (mínimo de 2).
- O áudio é enviado **inteiro** à AssemblyAI e o processamento pode levar alguns minutos, sem mais avisos na tela.
- O `.md` sai com o **texto literal** e o **texto com locutores** (`**Locutor A** (00:00:00–00:00:05): …`), e registra se o número de pessoas foi informado ou inferido.
- A transformação (Documentar/Comunicar) recebe a versão **com locutores** e mantém a autoria de cada fala.

No modo conversa em grupo, a transcrição é feita pela AssemblyAI (não pela OpenAI); a OpenAI só entra se você pedir a transformação.

Também dá pra diarizar um arquivo direto, sem o menu:
```bash
.venv/bin/python diarizar.py caminho/do/audio.m4a
```

Configuração avançada (opcional): `~/.voicenote/diarizacao.toml` muda endpoint e intervalos de consulta. Ler esse arquivo exige **Python 3.11+**; sem o arquivo, vale o padrão e qualquer Python 3.9+ serve.

---

## Quanto custa

Você paga direto aos provedores, na sua conta. O VoiceNote CLI não cobra nada.

| Uso | Provedor | Custo aproximado |
|---|---|---|
| Transcrição (`gpt-4o-mini-transcribe`) | OpenAI | ~**US$ 0,003 por minuto** de áudio (~US$ 0,18/hora) |
| Transformação Documentar/Comunicar (`gpt-5.4-mini`) | OpenAI | fração de centavo por transformação de uma nota comum (cobrado pelo tamanho do texto) |
| Diarização | AssemblyAI | **cobrada à parte**, por hora de áudio — veja a tabela de preços no site da AssemblyAI |

Preços mudam: a referência é sempre a página de preços de cada provedor. Os dois painéis mostram o gasto.

---

## Onde ficam os seus dados

Tudo fica **na sua máquina**, fora da pasta do código:

```txt
~/.voicenote/fila/          áudios esperando transcrição (as gravações nascem aqui)
~/.voicenote/transcripts/   os .md com as transcrições (e transformações)
~/.voicenote/processados/   áudios já transcritos
~/.voicenote/temp/          pedaços temporários de áudio longo
```

No Windows, `~` é a sua pasta de usuário (`C:\Users\<você>\.voicenote`). Pra usar outro lugar, defina `VOICENOTE_HOME` (ex.: `export VOICENOTE_HOME="$HOME/Documentos/voicenote"`).

**Por que fora da pasta do código:** um `git clean -fdx` ("limpa tudo e clona de novo") apaga até arquivo ignorado pelo git — e levaria suas transcrições junto.

O que sai da máquina: o áudio vai pra OpenAI (transcrição) e, só no modo conversa em grupo, pra AssemblyAI; o texto vai pra OpenAI só quando você pede a transformação. Mais nada.

---

## Compatibilidade — o que foi testado

Com honestidade, no dia do lançamento da 0.3.0:

| | Gravação | Clipboard | Situação |
|---|---|---|---|
| **macOS** | `avfoundation` | `pbcopy` | É onde o VoiceNote é usado no dia a dia: gravação, fatiamento, transcrição, transformação e diarização nasceram e rodam aqui. |
| **Linux** | `pulse` (PulseAudio/PipeWire) · `alsa` opcional | `wl-copy` / `xclip` / `xsel` | Testes automáticos passando (Python 3.9 e 3.12) e **gravação real testada** no Ubuntu com PipeWire. O fluxo completo, com transcrição pela API, ainda não foi rodado ao vivo no Linux. |
| **Windows** | `dshow` | `clip` | **Ainda não testado ao vivo.** O código foi escrito pra Windows (lista de microfones, teclado, clipboard com acento), mas falta alguém rodar. Se for você: obrigado — mande o [relato de teste](#reportar-um-problema). |

- Forçar um backend de gravação: `VOICENOTE_AUDIO_BACKEND=avfoundation|pulse|alsa|dshow`.
- Sem clipboard automático? O texto aparece no terminal e fica salvo no `.md` do mesmo jeito.
- A opção 2 (fila de arquivos) não depende de microfone e roda em qualquer sistema.

---

## Atualizar

**Sempre as duas coisas, nunca só a primeira:**

```bash
cd ~/voicenote-cli && git pull && .venv/bin/python -m pip install -r requirements.txt
```
```powershell
cd $HOME\voicenote-cli; git pull; .venv\Scripts\python -m pip install -r requirements.txt
```

> ⚠️ **Por que o `pip install` não é opcional.** Quando uma versão traz dependência nova (a 0.3.0 trouxe o `requests`), quem deu só `git pull` recebe um `ImportError` e conclui que o programa quebrou. Não quebrou: falta instalar.

Pra saber o que você está rodando:
```bash
.venv/bin/python voicenote.py --version
```
Essa flag responde **antes** de carregar qualquer dependência — de propósito: quem pergunta a versão quase sempre está com um problema, e a resposta não pode depender justamente da parte que pode estar quebrada.

A regra de leitura do [`CHANGELOG.md`](CHANGELOG.md) é uma só: **número do meio muda = recurso novo, nada quebra. Primeiro número muda = você tem trabalho a fazer.**

---

## Problemas comuns

| Sintoma | O que fazer |
|---|---|
| `Erro: ffmpeg, ffprobe não encontrado(s)` | Instale o ffmpeg (seção do seu sistema). No Windows, feche e abra o terminal depois. |
| `Erro: variável OPENAI_API_KEY não configurada` | [Defina a chave](#chaves-de-api) no mesmo terminal em que vai rodar. |
| `ModuleNotFoundError: No module named 'openai'` (ou `requests`) | Você rodou com o Python do sistema, não o do venv — use `.venv/bin/python` (`.venv\Scripts\python` no Windows) — ou faltou o `pip install -r requirements.txt`. |
| Barrinha sempre em "baixo" / transcrição vazia | Microfone errado ou sem permissão. A opção 3 do menu lista os dispositivos; confira a permissão de microfone do sistema. |
| "Conversa em grupo" não aparece | Falta `ASSEMBLYAI_API_KEY` (o programa diz o motivo na tela). |
| `incompatible architecture` (Mac) | Apague a pasta `.venv` e refaça o passo 3 da instalação. |
| Erro 401 da OpenAI ou da AssemblyAI | Chave errada, revogada ou conta sem crédito. |

---

## Reportar um problema

Abra uma **issue** em **github.com/GianValente/voicenote-cli/issues** — há dois modelos prontos:

- **Relato de teste** — funcionou ou não, conte como foi (sistema, versão do Python, o que você fez, o que esperava, o que aconteceu, a saída do terminal);
- **Problema de instalação** — travou antes de abrir o menu.

Inclua sempre a saída de `python voicenote.py --version`. **Antes de colar a saída do terminal, confira que não tem chave nenhuma nela** (a da OpenAI começa com `sk-`; a da AssemblyAI é uma sequência longa de letras e números).

---

## Para quem quer mexer no código

- `voicenote.py` — o programa (menu, gravação, transcrição, transformação).
- `diarizar.py` — diarização via AssemblyAI (também roda sozinho).
- `laco.py` — detector de trecho repetido na transcrição.
- `tests/` — testes automáticos, sem rede e sem chave:
  ```bash
  .venv/bin/python -m pip install pytest
  .venv/bin/python -m pytest -q tests
  ```

Dá pra ajustar no topo do `voicenote.py`: `MODEL`, `TRANSCRIPTION_PROMPT`, `CHUNK_SECONDS`, `FORMAT_MODEL` etc.

---

## Segurança

- As chaves ficam **fora** do código e **fora** do git (variável de ambiente ou arquivo protegido na sua pasta de usuário).
- O programa nunca imprime as chaves nem as coloca em mensagem de erro.
- Não versione nem compartilhe as chaves. Se uma vazar, revogue no painel do provedor e crie outra.

---

## Licença

[GNU GPL v3.0](LICENSE).
