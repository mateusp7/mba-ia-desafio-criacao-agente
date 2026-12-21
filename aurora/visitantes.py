import json
import sqlite3
from contextlib import closing
from datetime import date

from google.adk.tools import ToolContext

from aurora.reservas import APARTAMENTOS, DADOS, ESTADO_LOCAL

BANCO_VISITANTES = ESTADO_LOCAL / "visitantes.sqlite3"


def inserir_visitantes_iniciais(banco: sqlite3.Connection) -> None:
    visitantes = json.loads((DADOS / "visitantes.json").read_text())
    banco.executemany("""
        INSERT INTO visitantes (apartamento, nome, data)
        VALUES (:apartamento, :nome, :data)
    """, visitantes)


def inicializar_visitantes() -> None:
    ESTADO_LOCAL.mkdir(exist_ok=True)
    with closing(sqlite3.connect(BANCO_VISITANTES)) as banco, banco:
        banco.execute("BEGIN IMMEDIATE")
        if banco.execute("PRAGMA user_version").fetchone()[0] == 0:
            banco.execute("""
                CREATE TABLE visitantes (
                    apartamento TEXT NOT NULL,
                    nome TEXT NOT NULL,
                    data TEXT NOT NULL,
                    PRIMARY KEY (apartamento, nome, data)
                )
            """)
            inserir_visitantes_iniciais(banco)
            banco.execute("PRAGMA user_version = 1")


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante do apartamento da sessão, após confirmação.

    Args:
        nome: Nome da pessoa que vai visitar o apartamento.
        data: Data da visita no formato AAAA-MM-DD.
    """
    apartamento = tool_context.state.get("apartamento")
    if apartamento not in APARTAMENTOS:
        return {"status": "sessao_invalida"}

    nome = nome.strip()
    if not nome:
        return {"status": "nome_invalido"}

    try:
        data_validada = date.fromisoformat(data).isoformat()
    except ValueError:
        return {"status": "data_invalida"}
    if data_validada != data:
        return {"status": "data_invalida"}

    detalhes = {"nome": nome, "data": data}
    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        tool_context.request_confirmation(
            hint=f"Confirme a entrada de {nome} em {data} para o apartamento {apartamento}.",
            payload=detalhes,
        )
        tool_context.actions.skip_summarization = True
        return {"status": "aguardando_confirmacao"}
    if confirmacao.confirmed is not True:
        return {"status": "confirmacao_negada"}

    with closing(sqlite3.connect(BANCO_VISITANTES)) as banco, banco:
        banco.execute("""
            INSERT INTO visitantes (apartamento, nome, data)
            VALUES (?, ?, ?)
            ON CONFLICT (apartamento, nome, data) DO NOTHING
        """, (apartamento, nome, data))

    return {"status": "autorizada", **detalhes}


def listar_visitantes(apartamento: str) -> list[dict]:
    with closing(sqlite3.connect(BANCO_VISITANTES)) as banco:
        banco.row_factory = sqlite3.Row
        visitantes = banco.execute("""
            SELECT nome, data FROM visitantes
            WHERE apartamento = ?
            ORDER BY data, nome
        """, (apartamento,))
        return [dict(visitante) for visitante in visitantes]


def consultar_visitantes(
    tool_context: ToolContext, apartamento_solicitado: str | None = None
) -> dict:
    """Lista as autorizações de visita do apartamento da sessão.

    Args:
        apartamento_solicitado: Unidade sobre a qual o morador pediu informações.
            Omitir se ele pediu as próprias visitas sem indicar a unidade.
    """
    apartamento = tool_context.state.get("apartamento")
    if apartamento not in APARTAMENTOS:
        return {"status": "sessao_invalida"}
    if apartamento_solicitado is not None and apartamento_solicitado != apartamento:
        return {"status": "apartamento_fora_da_sessao"}

    return {"visitantes": listar_visitantes(apartamento)}
