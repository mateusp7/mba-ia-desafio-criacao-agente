import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from google.adk.runners import Runner
from google.adk.sessions import Session
from google.genai import types
from pydantic import BaseModel, StrictBool

from aurora.agentes import criar_agente
from aurora.confirmacoes import criar_resposta_de_confirmacao, listar_confirmacoes_pendentes
from aurora.reservas import APARTAMENTOS, RAIZ, inicializar_reservas, listar_reservas
from aurora.sessoes import APP_NAME, USER_ID, criar_servico_de_sessoes
from aurora.visitantes import inicializar_visitantes, listar_visitantes

load_dotenv(RAIZ / ".env")


class NovaSessao(BaseModel):
    apartamento: str


class NovaMensagem(BaseModel):
    texto: str


class DecisaoDeConfirmacao(BaseModel):
    id: str
    confirmado: StrictBool


@asynccontextmanager
async def lifespan(app: FastAPI):
    inicializar_reservas()
    inicializar_visitantes()
    app.state.sessoes = criar_servico_de_sessoes()
    modelo = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
    async with Runner(
        agent=criar_agente(modelo),
        app_name=APP_NAME,
        session_service=app.state.sessoes,
    ) as runner:
        app.state.runner = runner
        yield


app = FastAPI(lifespan=lifespan)


@app.post("/sessoes", status_code=201)
async def criar_sessao(dados: NovaSessao, request: Request):
    if dados.apartamento not in APARTAMENTOS:
        raise HTTPException(status_code=404, detail="Apartamento não encontrado")

    sessao = await request.app.state.sessoes.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        state={"apartamento": dados.apartamento},
    )
    return {"session_id": sessao.id}


async def obter_sessao(request: Request, session_id: str) -> Session:
    sessao = await request.app.state.sessoes.get_session(
        app_name=APP_NAME, user_id=USER_ID, session_id=session_id
    )
    if sessao is None:
        raise HTTPException(status_code=404, detail="Sessão não encontrada")
    return sessao


async def executar_mensagem(request: Request, session_id: str, mensagem: types.Content):
    if not os.getenv("GOOGLE_API_KEY"):
        raise HTTPException(status_code=503, detail="Configure GOOGLE_API_KEY no .env")

    resposta = ""
    async for evento in request.app.state.runner.run_async(
        user_id=USER_ID, session_id=session_id, new_message=mensagem
    ):
        if evento.is_final_response() and evento.content:
            resposta = "".join(
                parte.text or "" for parte in (evento.content.parts or [])
                if not parte.thought
            ) or resposta

    sessao = await obter_sessao(request, session_id)
    return {
        "resposta": resposta,
        "confirmacoes_pendentes": listar_confirmacoes_pendentes(sessao),
    }


@app.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, dados: NovaMensagem, request: Request):
    sessao = await obter_sessao(request, session_id)
    pendentes = listar_confirmacoes_pendentes(sessao)
    if pendentes:
        return {
            "resposta": "Responda à confirmação pendente para continuar.",
            "confirmacoes_pendentes": pendentes,
        }
    mensagem = types.Content(role="user", parts=[types.Part(text=dados.texto)])
    return await executar_mensagem(request, session_id, mensagem)


@app.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, dados: DecisaoDeConfirmacao, request: Request):
    sessao = await obter_sessao(request, session_id)
    pendentes = listar_confirmacoes_pendentes(sessao)
    if not any(confirmacao["id"] == dados.id for confirmacao in pendentes):
        raise HTTPException(status_code=409, detail="Confirmação pendente não encontrada")
    mensagem = criar_resposta_de_confirmacao(dados.id, dados.confirmado)
    return await executar_mensagem(request, session_id, mensagem)


@app.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str, request: Request):
    sessao = await obter_sessao(request, session_id)
    return [evento.model_dump(mode="json", by_alias=True) for evento in sessao.events]


@app.get("/apartamentos/{apartamento}/reservas")
def verificar_reservas(apartamento: str):
    return listar_reservas(apartamento)


@app.get("/apartamentos/{apartamento}/visitantes")
def verificar_visitantes(apartamento: str):
    return listar_visitantes(apartamento)
