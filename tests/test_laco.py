"""Laço de repetição na transcrição: detector puro (laco.py) + nova tentativa no CLI. Sem rede.

O texto de prova é SINTÉTICO, gerado aqui mesmo: uma abertura, um bloco de ~1.000
caracteres repetido 8 vezes com pequenas trocas de palavra (o formato do engasgo real
do modelo) e um fecho longo de fala que não se repete.
"""
import contextlib
import io
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import laco
import voicenote

_VOCAB = (
    "agente projeto cliente prazo entrega revisão equipe reunião proposta orçamento "
    "contrato dados relatório tela botão campo fluxo cadastro login senha servidor "
    "arquivo pasta versão teste ajuste erro melhoria ideia plano meta semana mês dia "
    "manhã tarde noite cedo depois antes agora logo sempre nunca talvez bastante pouco "
    "muito grande pequeno novo velho certo errado rápido lento simples difícil fácil "
    "claro escuro alto baixo primeiro segundo terceiro último próximo outro mesmo cada "
    "todo nenhum algum vários poucos muitos isso aquilo aqui ali lá onde quando como "
    "porque então mas porém também ainda já só apenas quase bem mal melhor pior junto "
    "separado aberto fechado pronto pendente feito faltando mandar enviar receber abrir "
    "fechar salvar apagar mudar trocar mover copiar colar ler escrever falar ouvir ver "
    "olhar pensar lembrar esquecer decidir combinar marcar cancelar adiar confirmar "
    "conferir validar medir contar somar dividir calcular comparar escolher usar testar "
    "rodar parar começar terminar continuar voltar seguir chegar sair entrar ficar "
    "mapa rota caminho porta janela mesa cadeira papel caneta livro página capítulo "
    "título nome número valor preço custo taxa nota ponto parte bloco linha coluna "
    "tabela gráfico imagem vídeo áudio som voz texto palavra frase pergunta resposta"
).split()


def _fala(rng, palavras):
    """Fala sintética sem repetição: frases de 8 a 14 palavras sorteadas."""
    frases, total = [], 0
    while total < palavras:
        n = rng.randint(8, 14)
        frase = " ".join(rng.choice(_VOCAB) for _ in range(n))
        frases.append(frase[0].upper() + frase[1:] + ".")
        total += n
    return " ".join(frases)


def _monta_prova():
    rng = random.Random(157)
    abertura = _fala(rng, 95)
    bloco = ("Então o primeiro ajuste geral " + _fala(rng, 150)).split()
    copias = []
    for k in range(8):
        palavras = list(bloco)
        for i in range(12 + k, len(palavras), 40):  # ~2,5% das palavras trocadas, diferente em cada cópia
            palavras[i] = f"troca{k}"
        copias.append(" ".join(palavras))
    fecho = "\n\n".join(_fala(rng, 120) for _ in range(5))
    texto = abertura + " "
    inicios = []
    for copia in copias:
        inicios.append(len(texto))
        texto += copia + " "
    fim = len(texto) - 1
    texto += "\n\n" + fecho
    return texto, inicios, fim


PROVA, OCORRENCIAS, FIM_DO_LACO = _monta_prova()


class DetectorTests(unittest.TestCase):
    def test_prova_sintetica_tem_o_tamanho_esperado(self):
        # garante que a prova cabe nos testes de "cabe/não cabe no áudio" abaixo
        self.assertGreater(len(PROVA) / 360, laco.LOOP_MAX_CHARS_PER_SEC)
        self.assertLess(len(PROVA) / 1800, laco.LOOP_MAX_CHARS_PER_SEC)
        self.assertGreater(len(PROVA) - FIM_DO_LACO, 3000)

    def test_pega_a_prova_com_8_copias(self):
        loop = laco.find_loop(PROVA)
        self.assertIsNotNone(loop)
        self.assertEqual(loop["copies"], 8)
        # cada cópia achada fica perto de uma ocorrência real: a âncora pode cair umas
        # palavras depois do começo, mas sempre bem dentro da mesma cópia (~1.000 caracteres)
        for achado, real in zip(loop["starts"], OCORRENCIAS):
            self.assertLess(abs(achado - real), 250)

    def test_colapsa_para_uma_copia_e_avisa(self):
        texto, loops = laco.collapse_all_loops(PROVA)
        self.assertEqual(len(loops), 1)
        self.assertIn("trecho repetido removido: 7 cópias", texto)
        self.assertEqual(texto.count("Então o primeiro ajuste geral"), 1)
        self.assertIsNone(laco.find_loop(texto))
        # o que vinha antes e depois do laço continua lá
        self.assertTrue(texto.startswith(PROVA[:OCORRENCIAS[0] - 40]))
        self.assertTrue(texto.endswith(PROVA[-2000:]))

    def test_fala_normal_nao_acusa(self):
        sem_laco = PROVA[:OCORRENCIAS[0]] + PROVA[FIM_DO_LACO:]
        self.assertIsNone(laco.find_loop(sem_laco))
        for parte in PROVA.split("\n\n")[1:]:
            self.assertIsNone(laco.find_loop(parte))

    def test_paragrafo_repetido_duas_vezes_nao_e_laco(self):
        bloco = PROVA[OCORRENCIAS[0]:OCORRENCIAS[1]]
        self.assertIsNone(laco.find_loop(bloco + " " + bloco))
        self.assertIsNotNone(laco.find_loop(bloco + " " + bloco + " " + bloco))

    def test_frase_curta_repetida_nao_conta(self):
        # bordão de fala (bem abaixo dos 200 caracteres) repetido muitas vezes não é laço
        self.assertIsNone(laco.find_loop("Então, tipo, eu acho que é isso aí, né. " * 6))

    def test_copias_com_palavras_trocadas_ainda_contam(self):
        base = PROVA[OCORRENCIAS[0]:OCORRENCIAS[1]].split()
        copias = []
        for k in range(4):
            palavras = list(base)
            for i in range(10 + k, len(palavras), 25):  # troca ~4% das palavras, diferente em cada cópia
                palavras[i] = f"variação{k}"
            copias.append(" ".join(palavras))
        loop = laco.find_loop("Abertura da fala que não se repete. " + " ".join(copias) + " E fechou.")
        self.assertIsNotNone(loop)
        self.assertEqual(loop["copies"], 4)


class FakeClient:
    """Client da OpenAI de mentira: devolve as respostas na ordem e anota os arquivos."""

    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.arquivos = []
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._create))

    def _create(self, model, file, **kwargs):
        self.arquivos.append(Path(file.name).name)
        return SimpleNamespace(text=self.respostas.pop(0))


LIMPO = PROVA[:OCORRENCIAS[0]] + PROVA[FIM_DO_LACO:FIM_DO_LACO + 3000]


class RetryTests(unittest.TestCase):
    def _roda(self, respostas, metades, duracao=360):
        with tempfile.TemporaryDirectory() as pasta:
            audio = Path(pasta) / "parte_001.m4a"
            audio.write_bytes(b"audio")
            arquivos_metade = []
            for i in range(len(metades)):
                p = Path(pasta) / "metades" / f"metade_{i}.m4a"
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(b"meia")
                arquivos_metade.append(p)
            client = FakeClient(respostas)
            tela = io.StringIO()
            with patch.object(voicenote, "split_in_half", return_value=arquivos_metade), \
                    patch.object(voicenote, "audio_duration_seconds", return_value=duracao), \
                    contextlib.redirect_stdout(tela):
                texto = voicenote.transcribe_part(client, audio)
            return texto, client.arquivos, tela.getvalue()

    def test_sem_laco_uma_chamada_so(self):
        texto, chamadas, _ = self._roda([LIMPO], metades=[1, 2])
        self.assertEqual(texto, LIMPO)
        self.assertEqual(chamadas, ["parte_001.m4a"])

    def test_laco_retranscreve_em_metades_e_fica_limpo(self):
        texto, chamadas, tela = self._roda(
            [PROVA, "primeira metade.", "segunda metade."], metades=[1, 2])
        self.assertEqual(texto, "primeira metade. segunda metade.")
        self.assertEqual(chamadas, ["parte_001.m4a", "metade_0.m4a", "metade_1.m4a"])
        self.assertIn("repetido 8x", tela)
        self.assertIn("sem repetição", tela)

    def test_sem_metades_tenta_a_mesma_parte_uma_vez(self):
        texto, chamadas, _ = self._roda([PROVA, LIMPO], metades=[])
        self.assertEqual(texto, LIMPO)
        self.assertEqual(chamadas, ["parte_001.m4a", "parte_001.m4a"])

    def test_laco_persiste_colapsa_e_avisa_na_tela(self):
        texto, chamadas, tela = self._roda([PROVA, PROVA], metades=[])
        self.assertEqual(len(chamadas), 2)  # uma tentativa extra, não mais
        self.assertIn("trecho repetido removido: 7 cópias", texto)
        self.assertIn("trecho repetido removido: 7 cópias", tela)
        self.assertEqual(texto.count("Então o primeiro ajuste geral"), 1)

    def test_laco_que_cabe_no_audio_so_marca_nada_some(self):
        texto, chamadas, tela = self._roda([PROVA, PROVA], metades=[], duracao=1800)
        self.assertEqual(len(chamadas), 2)
        self.assertIn("possível repetição", texto)
        self.assertNotIn("trecho repetido removido", texto)
        self.assertEqual(texto.count("Então o primeiro ajuste geral"), 8)
        self.assertIn("nada removido", tela)

    def test_sem_duracao_nao_apaga(self):
        texto, _, _ = self._roda([PROVA, PROVA], metades=[], duracao=None)
        self.assertNotIn("trecho repetido removido", texto)
        self.assertIn("possível repetição", texto)

    def test_nova_tentativa_falha_fica_com_o_primeiro_texto(self):
        client = FakeClient([PROVA])
        original = client.audio.transcriptions.create

        def create(**kw):
            if client.arquivos:
                client.arquivos.append("falhou")
                raise RuntimeError("timeout da API")
            return original(**kw)

        client.audio.transcriptions.create = create
        with tempfile.TemporaryDirectory() as pasta:
            audio = Path(pasta) / "parte_001.m4a"
            audio.write_bytes(b"audio")
            with patch.object(voicenote, "split_in_half", return_value=[]), \
                    patch.object(voicenote, "audio_duration_seconds", return_value=360), \
                    contextlib.redirect_stdout(io.StringIO()):
                texto = voicenote.transcribe_part(client, audio)
        self.assertIn("trecho repetido removido: 7 cópias", texto)
        self.assertTrue(texto.startswith(PROVA[:OCORRENCIAS[0] - 40]))

    def test_aviso_chega_no_markdown_salvo(self):
        with tempfile.TemporaryDirectory() as pasta, \
                patch.object(voicenote, "TRANSCRIPTS_DIR", Path(pasta)):
            texto, _, _ = laco.resolve_loops(PROVA, 360)
            salvo = voicenote.save_markdown(Path(pasta) / "gravacao.m4a", texto)
            self.assertIn("trecho repetido removido: 7 cópias", salvo.read_text(encoding="utf-8"))

    def test_transcribe_audio_usa_o_vigia_em_cada_parte(self):
        partes = [Path("p1.m4a"), Path("p2.m4a")]
        with patch.object(voicenote, "file_size_mb", return_value=10.0), \
                patch.object(voicenote, "audio_duration_seconds", return_value=900.0), \
                patch.object(voicenote, "split_audio", return_value=partes), \
                patch.object(voicenote, "transcribe_part", side_effect=["um", "dois"]) as vigia, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(voicenote.transcribe_audio(object(), Path("x.m4a")), "um\n\ndois")
        self.assertEqual([c.args[1] for c in vigia.call_args_list], partes)


PEDIDOS = " ".join(
    f"Para o cliente {n}, o pedido é de {q} caixas do produto padrão, com nota fiscal emitida no "
    f"mesmo dia, pagamento em trinta dias no boleto, retirada no depósito central e entrega na {d} "
    f"pela manhã, sem falta."
    for n, q, d in [("Silva", "dez", "segunda"), ("Souza", "vinte", "terça"), ("Pereira", "cinco", "quarta")])


class FalaRepetidaDePropositoTests(unittest.TestCase):
    """Três pedidos ditados no mesmo molde parecem 'laço' pro detector; apagar
    cópias aí sumiria com um pedido real e misturaria os outros."""

    def test_pedidos_no_tempo_normal_ficam_inteiros(self):
        self.assertIsNotNone(laco.find_loop(PEDIDOS))  # o detector acha; quem decide é resolve_loops
        texto, _, removeu = laco.resolve_loops(PEDIDOS, len(PEDIDOS) / 14)  # ~14 caracteres/s
        self.assertFalse(removeu)
        for nome in ["Silva", "Souza", "Pereira", "segunda", "terça", "quarta"]:
            self.assertIn(nome, texto)
        self.assertIn("possível repetição", texto)

    def test_prova_nao_cabe_em_6_min_e_e_colapsada(self):
        texto, _, removeu = laco.resolve_loops(PROVA, 360)
        self.assertTrue(removeu)
        self.assertEqual(texto.count("Então o primeiro ajuste geral"), 1)


class UltimaCopiaCortadaTests(unittest.TestCase):
    """Duas cópias inteiras + meia cópia no fim não podem virar só a meia."""

    def test_ultima_cortada_mantem_a_primeira_inteira(self):
        base = ("Para este pedido, confirme o nome do cliente, confira o endereço de entrega, revise "
                "todos os produtos separados, verifique a quantidade de cada embalagem e registre o "
                "resultado da conferência antes de encaminhar a remessa para o transporte. ")
        meia = base[:len(base) // 2]
        texto, _, removeu = laco.resolve_loops(base + base + meia, 1)  # 1 s: não cabe, colapsa
        self.assertTrue(removeu)
        self.assertIn(base.strip(), texto)  # a cópia inteira sobrevive


if __name__ == "__main__":
    unittest.main()
