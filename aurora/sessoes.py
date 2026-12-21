from google.adk.sessions import DatabaseSessionService

from aurora.reservas import ESTADO_LOCAL

APP_NAME = "aurora"
USER_ID = "moradores"


def criar_servico_de_sessoes() -> DatabaseSessionService:
    banco = ESTADO_LOCAL / "sessoes.sqlite3"
    return DatabaseSessionService(db_url=f"sqlite+aiosqlite:///{banco}")
