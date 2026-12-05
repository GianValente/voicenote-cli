"""Isolar o andaime da mensagem e escrever PARA o destinatário (pista Comunicar).

⚠️ A fixture abaixo é inventada: mesmo formato de uma gravação real (bloco de
andaime sobre testar o microfone, um "vamos lá", e então uma mensagem a uma pessoa
nomeada com requisitos marcados como importantes), conteúdo fictício.

Como a filtragem real de andaime/carga só acontece dentro do modelo (via API),
estas provas testam o que É determinístico e verificável sem rede: que a moldura
(FORMAT_FRAME) e o bloco da pista `Comunicar` carregam a instrução correta, com a
transcrição completa e fiel dentro do prompt — e, na prova 9, o COMPORTAMENTO
real do teto de retransformações, que é lógica do programa, não do modelo.
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import voicenote


DOCUMENTAR = voicenote.TRANSFORMATION_PATHS[0]
COMUNICAR = voicenote.TRANSFORMATION_PATHS[1]

FIXTURE_REPLICA = (
    "Beleza, deixa eu ver se o áudio tá saindo certo aqui... acho que trocou "
    "sozinho o dispositivo nas configurações de novo, depois eu resolvo isso com "
    "calma. Só uma anotação mesmo, nada a ver com o resto. Então, vamos lá. Isso "
    "aqui é uma mensagem pra Marina sobre o playtest do jogo novo: o requisito "
    "mais importante é que ela teste com pelo menos quatro jogadores, porque com "
    "menos que isso a mecânica de aliança não aparece. Outro ponto que também é "
    "importante: ela precisa anotar o tempo de cada rodada, isso é pra gente "
    "calibrar a duração da partida depois. E o terceiro, também importante: "
    "registrar em vídeo só o momento da votação final, porque é ali que a gente "
    "quer analisar com calma mais tarde."
)


def _prompt_para(pista):
    """Captura o prompt final enviado ao modelo para uma pista, sem chamar API."""
    capturados = []
    with patch.object(
        voicenote,
        "_ask",
        side_effect=lambda _client, prompt: capturados.append(prompt) or "SAÍDA",
    ):
        voicenote.format_transcript(object(), FIXTURE_REPLICA, pista, "")
    return capturados[0]


def _sem_quebras(texto):
    """Normaliza espaço em branco pra a asserção não depender de ONDE o prompt
    quebra linha — só o conteúdo importa aqui."""
    return " ".join(texto.split())


class IsolarEEnderecarTests(unittest.TestCase):
    def setUp(self):
        # O portão 1 vem antes da escolha de pista. Este arquivo testa o
        # laço de retransformação, então assume "sim, transformar".
        portao = patch.object(voicenote, "ask_transform_or_keep", return_value=True)
        portao.start()
        self.addCleanup(portao.stop)

    def _output_with_literal(self, directory):
        output_path = Path(directory) / "nota.md"
        output_path.write_text("LITERAL ORIGINAL\n", encoding="utf-8")
        return output_path

    # --- prova 1 --------------------------------------------------------
    # réplica com andaime + carga, pista Comunicar: a moldura isola ANTES de
    # formatar — instrui a descartar o andaime por inteiro, e a transcrição
    # completa (andaime incluso) chega ao modelo pra ele poder fazer essa escolha.
    def test_prova1_moldura_isola_andaime_da_carga(self):
        prompt = _prompt_para(COMUNICAR)
        plano = _sem_quebras(prompt)

        self.assertIn(FIXTURE_REPLICA, prompt)
        self.assertIn("ISOLATE BEFORE YOU WRITE", plano)
        self.assertIn("SCAFFOLDING", plano)
        self.assertIn("discarded entirely", plano)
        self.assertIn("só uma anotação", plano.lower())
        self.assertIn("vamos lá", plano.lower())

    # --- prova 2 --------------------------------------------------------
    # fala que nomeia destinatário: a moldura instrui a escrever PARA a pessoa
    # (2ª pessoa), não narrar SOBRE ela em 3ª.
    def test_prova2_escreve_para_destinatario_nao_sobre_ele(self):
        prompt = _prompt_para(COMUNICAR)

        self.assertIn("WRITE TO THE PERSON, NOT ABOUT THEM", prompt)
        self.assertIn("second person for the recipient", prompt)
        self.assertIn("Never narrate about sending", prompt)

    # --- prova 3 --------------------------------------------------------
    # fala SEM destinatário nomeado: a proibição de inventar destinatário ou
    # saudação continua inteira — só se relaxa o que a fala JÁ nomeou.
    def test_prova3_sem_destinatario_nomeado_proibicao_continua_inteira(self):
        prompt = _prompt_para(COMUNICAR)
        plano = _sem_quebras(prompt)

        self.assertIn(
            "Never invent a recipient or channel the person did not name.", plano
        )
        self.assertIn(
            "that prohibition stands in full for everything the speaker did not say",
            plano,
        )

    # --- prova 4 --------------------------------------------------------
    # carga longa com 3 requisitos marcados como importantes: o bloco do
    # `Comunicar` proíbe explicitamente cortar requisito marcado pra caber
    # no orçamento — quem encolhe é o andaime e a prolixidade, não o requisito.
    def test_prova4_orcamento_nao_pode_cortar_requisito_marcado(self):
        prompt = _prompt_para(COMUNICAR)
        plano = _sem_quebras(prompt)

        self.assertIn("Never cut a requirement the speaker marked as important", plano)
        self.assertIn("never a marked requirement", plano)

    # --- prova 5 --------------------------------------------------------
    # mesmo caso da prova 4: se não couber sem perder requisito, o bloco manda
    # entregar maior E dizer isso na própria saída.
    def test_prova5_estourar_orcamento_precisa_ser_dito_na_saida(self):
        prompt = _prompt_para(COMUNICAR)
        plano = _sem_quebras(prompt)

        self.assertIn(
            "deliver it at whatever length that takes and say so, inside the output "
            "itself, that it went over budget",
            plano,
        )

    # --- prova 6 --------------------------------------------------------
    # fala curta que cabe: o bloco proíbe encher de enchimento só pra alcançar
    # o orçamento de 500.
    def test_prova6_fala_curta_nao_ganha_enchimento(self):
        prompt = _prompt_para(COMUNICAR)

        self.assertIn("Do not pad a short message with filler", prompt)
        self.assertIn("up to 500 characters", prompt)

    # --- prova 7 --------------------------------------------------------
    # saída não pode ter `**` nem `#`: regra explícita na moldura, valendo
    # pras duas pistas (não é regra só do Comunicar).
    def test_prova7_saida_e_texto_puro_sem_negrito_nem_titulo(self):
        prompt_comunicar = _prompt_para(COMUNICAR)
        prompt_documentar = _prompt_para(DOCUMENTAR)

        for prompt in (prompt_comunicar, prompt_documentar):
            self.assertIn(
                "never use **bold**, # headings or any other markdown formatting",
                prompt,
            )

    # --- prova 8 --------------------------------------------------------
    # `Documentar` na mesma fala: sem teto de tamanho (o orçamento é só do
    # `Comunicar`), e mantém a estrutura (contexto, pontos-chave, decisões).
    def test_prova8_documentar_sem_teto_mantem_estrutura(self):
        prompt_documentar = _prompt_para(DOCUMENTAR)
        prompt_comunicar = _prompt_para(COMUNICAR)

        self.assertNotIn("SIZE BUDGET", prompt_documentar)
        self.assertNotIn("500 characters", prompt_documentar)
        self.assertIn("SIZE BUDGET", prompt_comunicar)
        self.assertIn("main themes", prompt_documentar)
        self.assertIn("what was actually decided", prompt_documentar)

    # --- prova 9 --------------------------------------------------------
    # 3 retransformações: a 4ª não é oferecida (ask_transformation_instruction
    # não é chamada uma 4ª vez), e o programa ANUNCIA que chegou ao teto —
    # isso é comportamento do laço em offer_formatting, não do modelo.
    def test_prova9_teto_de_tres_retransformacoes_anuncia_e_para(self):
        with tempfile.TemporaryDirectory() as directory:
            output_path = self._output_with_literal(directory)
            output = io.StringIO()
            with patch.object(
                voicenote, "choose_transformation_path", return_value=COMUNICAR
            ), patch.object(
                voicenote,
                "format_transcript",
                side_effect=["V1", "V2", "V3", "V4"],
            ) as format_mock, patch.object(
                voicenote,
                "ask_transformation_instruction",
                side_effect=["ajuste 1", "ajuste 2", "ajuste 3"],
            ) as ask_instruction, patch.object(
                voicenote, "copy_to_clipboard"
            ), contextlib.redirect_stdout(output):
                resultado = voicenote.offer_formatting(
                    object(), "LITERAL ORIGINAL", output_path
                )

            self.assertEqual(format_mock.call_count, 4)
            self.assertEqual(ask_instruction.call_count, 3)
            self.assertEqual(resultado, voicenote.TRANSFORMATION_APPLIED)

            screen = output.getvalue()
            self.assertIn("Chegou ao teto de 3 retransformações", screen)
            self.assertIn(str(output_path), screen)

            saved = output_path.read_text(encoding="utf-8")
            self.assertIn("V4", saved)
            self.assertNotIn("V1", saved)
            self.assertNotIn("V2", saved)
            self.assertNotIn("V3", saved)

    # --- prova 10 ---------------------------------------------------------
    # isolar ≠ resumir: a moldura diz isso explicitamente, e proíbe encurtar
    # requisito, nome ou detalhe dentro da carga.
    def test_prova10_isolar_nao_e_resumir(self):
        prompt = _prompt_para(COMUNICAR)
        plano = _sem_quebras(prompt)

        self.assertIn("Isolating is not summarizing", plano)
        self.assertIn(
            "a requirement, name or detail inside the payload is never shortened, "
            "softened or dropped",
            plano,
        )


if __name__ == "__main__":
    unittest.main()
