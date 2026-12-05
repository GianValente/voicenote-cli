"""Configuração comum dos testes (pytest).

- Põe a raiz do repositório no caminho de import (voicenote.py, diarizar.py, laco.py).
- Aponta VOICENOTE_HOME pra uma pasta temporária ANTES de importar o voicenote,
  pra nenhum teste tocar nos seus dados reais em ~/.voicenote.
- Tira ASSEMBLYAI_API_KEY e OPENAI_API_KEY do ambiente: os testes nunca usam rede
  nem chave de verdade.
"""
import os
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

os.environ["VOICENOTE_HOME"] = tempfile.mkdtemp(prefix="voicenote-testes-")
os.environ.pop("ASSEMBLYAI_API_KEY", None)
os.environ.pop("OPENAI_API_KEY", None)
