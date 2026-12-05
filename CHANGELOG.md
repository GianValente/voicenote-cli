# Mudancas

Versionado em [SemVer](https://semver.org/lang/pt-BR/).

⭐ **A regra de leitura, e e a unica que voce precisa:**
**MAIOR = voce tem trabalho a fazer.** MENOR = recurso novo, nada quebra.
CORRECAO = conserto.

⚠️ **Atualizar e sempre DUAS coisas.** `git pull` sozinho nao basta: quando uma
versao traz dependencia nova, o programa quebra com `ImportError` e parece
defeito. O comando inteiro esta no README, secao *Atualizar*.

---

## 0.3.0 — 2026-12-04

Versao MENOR: recurso novo, nada do que voce ja usava quebra. Mas tem
dependencia nova — leia o *Atualizar* abaixo.

### Novo
- **Diarizacao ("quem falou quando") saiu de "em construcao".** Opcional, pela
  AssemblyAI, com chave propria em `ASSEMBLYAI_API_KEY` (ou no arquivo
  `~/.assemblyai_api_key`, permissao 600). Com a chave, o programa pergunta
  "Quem esta falando?" (Individual / Conversa em grupo) e quantas pessoas falam
  (ENTER = ele infere). O `.md` sai com o texto literal e o texto por locutor, e
  registra se o numero de pessoas foi informado ou inferido. **Sem a chave, o
  modo nem aparece e o resto funciona igual.**
- **Transformacao em duas pistas: Documentar e Comunicar.** Documentar vira ata
  (temas, decisoes, o que foi marcado como importante, o que ficou em aberto;
  com locutores, diz quem apontou o que). Comunicar vira mensagem pronta pra
  colar (tira o "testando... vamos la", poe o ponto principal na frente, escreve
  PARA a pessoa nomeada). ENTER deixa o programa escolher a pista pela fala.
- **Retransformar com instrucao**: ate 3 ajustes por nota, sempre a partir do
  texto literal, com as instrucoes se somando.
- **Vigia de laco na transcricao**: quando o modelo repete o mesmo trecho
  varias vezes, o programa tenta de novo em duas metades; se ainda vier
  repetido, so apaga copias quando o texto nao cabe na duracao do audio — e
  sempre avisa no proprio texto.
- **Vocabulario opcional** (`~/.voicenote/vocabulario.txt`): nomes proprios que
  o modelo costuma errar viram dica na transcricao.
- Windows: microfone escolhido pelo **numero** na lista; texto com acento vai
  certo pro clipboard.
- Se o ffmpeg morre logo ao gravar (microfone errado, backend errado), o
  programa mostra o motivo em vez de seguir com um arquivo vazio.
- Audio longo em WAV (PCM) e outros codecs que nao sao AAC agora e fatiado
  certo: os pedacos sao recodificados pra AAC (antes o ffmpeg falhava ao cortar).
- Erro de provedor sai na tela sem chave e sem o corpo bruto da resposta.
- Ctrl+C durante a gravacao encerra o ffmpeg junto (nada fica gravando em
  segundo plano).
- Python abaixo de 3.9 recebe uma mensagem clara logo na partida.
- **Troca de provedor sem editar codigo:** `VOICENOTE_TRANSCRIBE_MODEL` e
  `VOICENOTE_FORMAT_MODEL` (opcionais; padrao = os modelos de sempre) trocam o
  modelo de transcricao e de transformacao. Junto com `OPENAI_BASE_URL` (lida
  pelo SDK `openai`), apontam as duas pra qualquer servidor compativel com a API
  da OpenAI — a mesma base vale pras duas. README ganhou a secao "Usar outro
  provedor (inclusive open source e gratis)", dizendo o que foi testado e o que
  e so caminho sugerido.
- **`AGENTS.md`**: guia curto pra agentes de codigo (Codex, Claude Code etc.)
  adaptarem o projeto — arquitetura, onde trocar cada provedor, testes, o que
  nunca commitar.
- Testes automaticos em `tests/` (sem rede, sem chave).

### Mudou — e vale ler
- **A formatacao da 0.2.0 (E-mail, WhatsApp, Devolutiva, Lista de tarefas,
  Prompt) foi substituida** pelas duas pistas acima. Primeiro o programa
  pergunta *se* voce quer transformar (ENTER = nao, fica so o literal); so
  depois pergunta *como*.
- A transformacao agora tambem e oferecida na opcao 2 (fila), um arquivo por vez.
- O menu mostra a versao (e, num clone do git, branch e commit) — ajuda a
  reportar problema.
- Python minimo declarado: **3.9**. O arquivo opcional
  `~/.voicenote/diarizacao.toml` so e lido com Python 3.11+.

### Atualizar
**Tem dependencia nova (`requests`).** Rode o comando inteiro, nao so o
`git pull`:

    cd ~/voicenote-cli && git pull && .venv/bin/python -m pip install -r requirements.txt

(No Windows: `.venv\Scripts\python -m pip install -r requirements.txt`.)
Sem isso, a diarizacao avisa que falta o `requests` — o resto funciona.

---

## 0.2.0 — 2026-09-10

Primeira versao com numero. As anteriores existiram, mas nao eram
identificaveis: nao havia `__version__`, nem tag, nem este arquivo — e sem isso
ninguem consegue dizer o que esta rodando.

### Novo
- **Segunda camada de formatacao da transcricao.** A transcricao crua passa por
  um passo de formatacao com intencao declarada (nota, email, lista). O prompt
  foi partido em **duas chamadas** de proposito: um prompt nao pode aplicar um
  formato e decidir nao aplica-lo ao mesmo tempo — misturar as duas tarefas
  degrada as duas.
- **`--version`** (e `-V`), respondido antes do menu.

### Mudou — e vale ler
- 🔴 **Os seus dados sairam de dentro do clone do git.** Antes, `fila/`,
  `transcripts/`, `processados/` e `temp/` eram criados dentro da pasta clonada.
  Agora vao para `~/.voicenote/` (ou o que estiver em `$VOICENOTE_HOME`).

  **Por que:** `git clean -fdx` apaga arquivo ignorado junto — e e o que se
  digita quando alguem diz "limpa tudo e clona de novo". Ser ignorado pelo git
  **nao e protecao**: e o que faz a limpeza levar sem perguntar e o `status` nao
  avisar. Suas transcricoes estavam nessa posicao.

  **Voce precisa fazer algo?** Provavelmente nao. Se ja havia dados na pasta
  antiga, o programa **continua usando ela** e avisa como mover — nada some, e a
  mudanca so vale para instalacao nova. O aviso so aparece se a sua pasta de
  dados for mesmo um clone de git.

### Ainda nao
- **Diarizacao** ("quem falou quando") esta em construcao e sera **opcional**,
  com chave de API propria. Nao esta nesta versao.
