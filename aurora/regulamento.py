import re
import unicodedata
from collections import Counter

from google.adk.tools import ToolContext

from aurora.reservas import DADOS

_TITULO_CAPITULO = r"^## Capítulo ([IVXLCDM]+): (.+)$"
_INICIO_ARTIGO = r"(?=^\*\*Art\. \d+\.\*\*)"
_PALAVRAS_COMUNS = set(
    "a ao aos as ate com da das de do dos e em na nas no nos o os ou "
    "para por qual quais que se um uma".split()
)

partes = re.split(
    _TITULO_CAPITULO,
    (DADOS / "regulamento.md").read_text(encoding="utf-8"),
    flags=re.MULTILINE,
)
CAPITULOS = {
    numero: (titulo, corpo)
    for numero, titulo, corpo in zip(partes[1::3], partes[2::3], partes[3::3], strict=True)
}
INDICE_REGULAMENTO = "\n".join(
    f"{numero}: {titulo}" for numero, (titulo, _) in CAPITULOS.items()
)


def _palavras(texto: str) -> set[str]:
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    sem_acentos = "".join(letra for letra in decomposto if not unicodedata.combining(letra))
    return {
        palavra.removesuffix("s") if len(palavra) > 3 else palavra
        for palavra in re.findall(r"\w+", sem_acentos)
        if palavra not in _PALAVRAS_COMUNS
    }


def _pontuar(trechos: list[str], termos: set[str], pergunta: set[str]) -> list[float]:
    correspondencias = [_palavras(trecho) & termos for trecho in trechos]
    frequencias = Counter(termo for tokens in correspondencias for termo in tokens)
    return [
        sum((2 if termo in pergunta else 1) / frequencias[termo] for termo in tokens)
        for tokens in correspondencias
    ]


def consultar_regulamento(
    capitulo: str, termos: list[str], tool_context: ToolContext | None = None
) -> dict:
    """Busca o artigo mais relevante em um capítulo do regulamento.

    Args:
        capitulo: Número romano do capítulo, conforme o índice.
        termos: Palavras específicas da pergunta e sinônimos usados em regulamentos.
    """
    secao = CAPITULOS.get(capitulo.strip().upper())
    if secao is None:
        return {"status": "capitulo_invalido"}

    titulo, corpo = secao
    conteudo = tool_context.user_content if tool_context else None
    partes = (conteudo.parts or []) if conteudo else []
    pergunta = _palavras(" ".join(parte.text or "" for parte in partes))
    palavras = _palavras(" ".join(termos)) | pergunta
    artigos = re.split(_INICIO_ARTIGO, corpo, flags=re.MULTILINE)[1:]
    pontuacoes = _pontuar(artigos, palavras, pergunta)
    melhor = max(pontuacoes, default=0)
    if not melhor:
        return {"status": "sem_resultado"}

    artigo = artigos[pontuacoes.index(melhor)]
    paragrafos = artigo.strip().split("\n\n")
    pontuacoes = _pontuar(paragrafos, palavras, pergunta)
    maior_pontuacao = max(pontuacoes)
    relevantes = [
        paragrafo
        for paragrafo, pontuacao in zip(paragrafos, pontuacoes, strict=True)
        if pontuacao == maior_pontuacao
    ]
    referencia = re.match(r"\*\*(Art\. \d+)\.\*\*", artigo).group(1)
    return {
        "status": "encontrado",
        "capitulo": titulo,
        "artigo": referencia,
        "trecho": "\n\n".join(relevantes),
    }
