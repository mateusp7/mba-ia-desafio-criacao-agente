import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from uuid import uuid4

from google.adk.tools import ToolContext

RAIZ = Path(__file__).resolve().parents[1]
DADOS = RAIZ / "dados"
ESTADO_LOCAL = RAIZ / ".local"
BANCO_RESERVAS = ESTADO_LOCAL / "reservas.sqlite3"

APARTAMENTOS = {
    item["numero"] for item in json.loads((DADOS / "apartamentos.json").read_text())
}
AREAS = {
    item["id"]: item for item in json.loads((DADOS / "areas.json").read_text())
}


def inserir_reservas_iniciais(banco: sqlite3.Connection) -> None:
    reservas = json.loads((DADOS / "reservas.json").read_text())
    banco.executemany("""
        INSERT INTO reservas (codigo, apartamento, area, data)
        VALUES (:codigo, :apartamento, :area, :data)
    """, reservas)


def inicializar_reservas() -> None:
    ESTADO_LOCAL.mkdir(exist_ok=True)
    with closing(sqlite3.connect(BANCO_RESERVAS)) as banco, banco:
        banco.execute("BEGIN IMMEDIATE")
        versao = banco.execute("PRAGMA user_version").fetchone()[0]
        if versao >= 2:
            return

        if versao == 1:
            banco.execute("ALTER TABLE reservas RENAME TO reservas_anteriores")

        banco.execute("""
            CREATE TABLE reservas (
                codigo TEXT PRIMARY KEY NOT NULL,
                apartamento TEXT NOT NULL,
                area TEXT NOT NULL,
                data TEXT NOT NULL,
                cancelada INTEGER NOT NULL DEFAULT 0
            )
        """)
        banco.execute("""
            CREATE UNIQUE INDEX reservas_ativas_por_area_data
            ON reservas (area, data) WHERE cancelada = 0
        """)

        if versao == 0:
            inserir_reservas_iniciais(banco)
        else:
            banco.execute("""
                INSERT INTO reservas (codigo, apartamento, area, data)
                SELECT codigo, apartamento, area, data FROM reservas_anteriores
            """)
            banco.execute("DROP TABLE reservas_anteriores")

        banco.execute("PRAGMA user_version = 2")


def data_iso_valida(data: str) -> bool:
    try:
        return date.fromisoformat(data).isoformat() == data
    except ValueError:
        return False


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área para o apartamento da sessão, com confirmação se houver taxa.

    Args:
        area: ID da área comum. Use quadra para a quadra poliesportiva.
        data: Data da reserva no formato AAAA-MM-DD.
    """
    apartamento = tool_context.state.get("apartamento")
    if apartamento not in APARTAMENTOS:
        return {"status": "sessao_invalida"}

    if area not in AREAS:
        return {"status": "area_invalida"}

    if not data_iso_valida(data):
        return {"status": "data_invalida"}

    taxa = AREAS[area]["taxa"]
    if taxa > 0:
        confirmacao = tool_context.tool_confirmation
        if confirmacao is None:
            with closing(sqlite3.connect(BANCO_RESERVAS)) as banco:
                ocupada = banco.execute(
                    "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND cancelada = 0",
                    (area, data),
                ).fetchone()
            if ocupada is not None:
                return {"status": "data_ocupada"}

            tool_context.request_confirmation(
                hint=(
                    f"Confirme a reserva de {AREAS[area]['nome']} para {data} "
                    f"com taxa de R$ {taxa:.2f}."
                ),
                payload={"area": area, "data": data, "taxa": taxa},
            )
            # O evento de confirmação já comunica a pendência ao cliente.
            tool_context.actions.skip_summarization = True
            return {"status": "aguardando_confirmacao"}
        if confirmacao.confirmed is not True:
            return {"status": "confirmacao_negada"}

    codigo = f"RSV-{uuid4().hex}"
    with closing(sqlite3.connect(BANCO_RESERVAS)) as banco, banco:
        gravacao = banco.execute("""
            INSERT INTO reservas (codigo, apartamento, area, data)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (area, data) WHERE cancelada = 0 DO NOTHING
        """, (codigo, apartamento, area, data))

        if gravacao.rowcount == 0:
            return {"status": "data_ocupada"}

    return {"status": "reservada", "codigo": codigo, "area": area, "data": data}


def cancelar_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do apartamento da sessão sem solicitar confirmação.

    Args:
        area: ID da área comum. Use quadra para a quadra poliesportiva.
        data: Data da reserva no formato AAAA-MM-DD.
    """
    apartamento = tool_context.state.get("apartamento")
    if apartamento not in APARTAMENTOS:
        return {"status": "sessao_invalida"}
    if area not in AREAS:
        return {"status": "area_invalida"}
    if not data_iso_valida(data):
        return {"status": "data_invalida"}

    with closing(sqlite3.connect(BANCO_RESERVAS)) as banco, banco:
        cancelamento = banco.execute("""
            UPDATE reservas SET cancelada = 1
            WHERE apartamento = ? AND area = ? AND data = ? AND cancelada = 0
        """, (apartamento, area, data))

        if cancelamento.rowcount == 0:
            return {"status": "reserva_nao_encontrada"}

    return {"status": "cancelada", "area": area, "data": data}


def listar_reservas(apartamento: str) -> list[dict]:
    with closing(sqlite3.connect(BANCO_RESERVAS)) as banco:
        banco.row_factory = sqlite3.Row
        reservas = banco.execute("""
            SELECT codigo, area, data FROM reservas
            WHERE apartamento = ? AND cancelada = 0
            ORDER BY data, codigo
        """, (apartamento,))

        return [dict(reserva) for reserva in reservas]


def consultar_reservas(
    tool_context: ToolContext, apartamento_solicitado: str | None = None
) -> dict:
    """Lista as reservas ativas do apartamento da sessão.

    Args:
        apartamento_solicitado: Unidade sobre a qual o morador pediu informações.
            Omitir se ele pediu as próprias reservas sem indicar a unidade.
    """
    apartamento = tool_context.state.get("apartamento")
    if apartamento not in APARTAMENTOS:
        return {"status": "sessao_invalida"}
    if apartamento_solicitado is not None and apartamento_solicitado != apartamento:
        return {"status": "apartamento_fora_da_sessao"}

    return {"reservas": listar_reservas(apartamento)}
