"""Detector de laço de repetição na transcrição.

O modelo de transcrição às vezes "engasga": repete o mesmo trecho várias vezes seguidas,
com pequenas trocas de palavra entre as cópias (já foi visto um bloco de ~1.000 caracteres
repetido 8 vezes). Este módulo é PURO (sem rede, sem arquivo): só olha o texto.

Regra: um laço é um bloco de pelo menos LOOP_MIN_CHARS caracteres que aparece pelo menos
LOOP_MIN_COPIES vezes EM SEQUÊNCIA. "Mesmo bloco" não é igualdade exata: duas cópias
contam como iguais quando os trigramas de palavras delas se parecem (coeficiente de Dice
>= LOOP_SIMILARITY). Uma palavra trocada não quebra a semelhança; assunto diferente quebra.
"""
import re as _laco_re

LOOP_MIN_CHARS = 200      # bloco menor que isso não conta (frase curta repetida é fala normal)
LOOP_MIN_COPIES = 3       # quantas cópias seguidas viram laço
LOOP_SIMILARITY = 0.6     # Dice dos trigramas de palavras entre duas cópias vizinhas
LOOP_ANCHOR_WORDS = 6     # tamanho da "âncora": sequência de palavras que marca o início de cada cópia
LOOP_MAX_CHARS_PER_SEC = 20  # fala rápida em pt-BR dá ~15 caracteres/s; acima disso o texto não cabe no áudio
LOOP_WARNING = ("[⚠ trecho repetido removido: {removed} cópias — o texto não cabia na duração do áudio; "
                "confira este ponto no áudio]")
LOOP_MARK = ("[⚠ possível repetição: o trecho a seguir aparece {copies}x seguidas; nada foi removido, "
             "confira no áudio]")


def _loop_words(text):
    """Palavras (minúsculas, sem pontuação) com a posição de cada uma no texto original."""
    return [(m.group(0).lower(), m.start(), m.end()) for m in _laco_re.finditer(r"\w+", text)]


def _loop_trigrams(tokens):
    return {tuple(tokens[i:i + 3]) for i in range(len(tokens) - 2)}


def _loop_similar(a, b):
    """Dice dos trigramas: 1.0 = mesmas sequências de palavras, 0.0 = nada em comum."""
    ta, tb = _loop_trigrams(a), _loop_trigrams(b)
    if not ta or not tb:
        return 0.0
    return 2 * len(ta & tb) / (len(ta) + len(tb))


def find_loop(text):
    """Acha o maior laço do texto. Devolve None ou um dict com:
    copies (quantas cópias), starts (posição em caracteres do início de cada cópia),
    end (posição em caracteres do fim aproximado da última cópia — só pra relatório).

    Como acha: cada sequência de LOOP_ANCHOR_WORDS palavras que aparece 3+ vezes é candidata
    a "começo de cópia". O texto entre duas ocorrências vizinhas é uma cópia; se as cópias
    vizinhas são parecidas e grandes o bastante, é laço. A última cópia não tem âncora depois
    dela, então é comparada com um pedaço do mesmo tamanho da anterior."""
    words = _loop_words(text)
    tokens = [w for w, _, _ in words]
    n = LOOP_ANCHOR_WORDS
    positions = {}
    for i in range(len(tokens) - n + 1):
        positions.setdefault(tuple(tokens[i:i + n]), []).append(i)

    def big(a, b):  # o bloco de palavras [a, b) tem o tamanho mínimo em caracteres?
        return words[b - 1][2] - words[a][1] >= LOOP_MIN_CHARS

    best = None
    for occ in positions.values():
        if len(occ) < LOOP_MIN_COPIES - 1:
            continue
        # blocos entre âncoras vizinhas: occ[i] -> occ[i+1]
        i = 0
        while i < len(occ) - 1:
            if not big(occ[i], occ[i + 1]):
                i += 1
                continue
            j = i + 1  # occ[i..j] são começos de cópias confirmadas (a de occ[j] ainda não)
            while (j + 1 < len(occ) and big(occ[j], occ[j + 1])
                   and _loop_similar(tokens[occ[j - 1]:occ[j]], tokens[occ[j]:occ[j + 1]]) >= LOOP_SIMILARITY):
                j += 1
            # a cópia que começa em occ[j] não tem âncora depois. Pode ter sido cortada no meio
            # (o modelo bate no teto de saída) ou ir desviando pro fim: compara só a 1ª metade.
            size = occ[j] - occ[j - 1]
            half = max(size // 2, 3)
            tail = tokens[occ[j]:occ[j] + half]
            if len(tail) == half and _loop_similar(tokens[occ[j - 1]:occ[j - 1] + half], tail) >= LOOP_SIMILARITY:
                starts, end_word = occ[i:j + 1], min(occ[j] + size, len(tokens))
            else:
                starts, end_word = occ[i:j], occ[j]
            if len(starts) >= LOOP_MIN_COPIES:
                found = {"copies": len(starts), "starts": [words[k][1] for k in starts],
                         "end": words[end_word - 1][2]}
                # vale o laço com mais cópias; empate, o que cobre mais texto
                key = (found["copies"], found["end"] - found["starts"][0])
                if best is None or key > (best["copies"], best["end"] - best["starts"][0]):
                    best = found
            i = j
    return best


def collapse_loop(text, loop):
    """Deixa só UMA cópia e põe um aviso visível no lugar das que saíram. Fica a última (emenda
    no que vem depois), a menos que ela tenha saído cortada — mais curta que a 1ª em mais de 20%
    (o modelo bateu no teto de saída). Aí fica a 1ª, inteira, e a última, depois do aviso: um
    pedaço repetido é melhor que fala perdida."""
    first, last = loop["starts"][0], loop["starts"][-1]
    first_size = loop["starts"][1] - first
    last_size = loop["end"] - last
    if last_size < 0.8 * first_size:
        removed = loop["copies"] - 2
        if removed <= 0:
            return text
        warning = LOOP_WARNING.format(removed=removed, copies=loop["copies"])
        return text[:loop["starts"][1]] + warning + " " + text[last:]
    removed = loop["copies"] - 1
    warning = LOOP_WARNING.format(removed=removed, copies=loop["copies"])
    return text[:first] + warning + " " + text[last:]


def collapse_all_loops(text, max_rounds=10):
    """Colapsa todos os laços (um por rodada). Devolve (texto, lista de laços achados)."""
    loops = []
    for _ in range(max_rounds):
        loop = find_loop(text)
        if not loop:
            break
        loops.append(loop)
        text = collapse_loop(text, loop)
    return text, loops


def text_fits_audio(text, duration_secs):
    """O texto cabe na duração do áudio? Sem duração conhecida, responde que cabe (na dúvida, não apaga)."""
    if not duration_secs or duration_secs <= 0:
        return True
    return len(text) / duration_secs <= LOOP_MAX_CHARS_PER_SEC


def resolve_loops(text, duration_secs):
    """Decide o que fazer com um laço que sobreviveu à nova tentativa. Devolve (texto, laços, removeu).

    Só APAGA cópias quando o texto não cabe na duração do áudio — aí a repetição é do modelo, não
    da fala. Fala repetida de propósito (lista de pedidos, ditado com molde fixo) cabe no áudio:
    fica inteira, só com uma marca antes do trecho. Apagar nesse caso sumiria com falas reais."""
    loops = []
    removed = False
    for _ in range(10):
        loop = find_loop(text)
        if not loop or text_fits_audio(text, duration_secs):
            break
        loops.append(loop)
        text = collapse_loop(text, loop)
        removed = True
    if not removed:
        loop = find_loop(text)
        if loop:
            loops.append(loop)
            first = loop["starts"][0]
            text = text[:first] + LOOP_MARK.format(copies=loop["copies"]) + " " + text[first:]
    return text, loops, removed
