"""Orquestador del Módulo 6 (Supervisor jerárquico) + aprobación humana + checkpointer.

    supervisor <-> investigador / analista
    supervisor -> sintesis -> [¿crítica?] -> aprobacion (interrupt) -> publicar
"""

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app.agents.analyst_agent import crear_nodo_analista
from app.agents.research_agent import crear_nodo_investigador
from app.agents.supervisor import crear_nodo_sintesis, crear_nodo_supervisor, enrutar
from app.hitl import crear_nodo_publicar, enrutar_aprobacion, nodo_aprobacion
from app.llm import get_llm
from app.state import State


def _despues_de_sintesis(state: State) -> str:
    return "aprobacion" if state.get("motivo_critico") else END


def construir_grafo(redis, checkpointer: BaseCheckpointSaver, llm: BaseChatModel | None = None):
    llm = llm or get_llm()

    grafo = StateGraph(State)
    grafo.add_node("supervisor", crear_nodo_supervisor(llm))
    grafo.add_node("investigador", crear_nodo_investigador(llm))
    grafo.add_node("analista", crear_nodo_analista(llm))
    grafo.add_node("sintesis", crear_nodo_sintesis(llm))
    grafo.add_node("aprobacion", nodo_aprobacion)
    grafo.add_node("publicar", crear_nodo_publicar(redis))

    grafo.add_edge(START, "supervisor")
    grafo.add_conditional_edges("supervisor", enrutar)
    grafo.add_edge("investigador", "supervisor")
    grafo.add_edge("analista", "supervisor")
    grafo.add_conditional_edges("sintesis", _despues_de_sintesis, ["aprobacion", END])
    grafo.add_conditional_edges("aprobacion", enrutar_aprobacion, ["publicar", END])
    grafo.add_edge("publicar", END)

    return grafo.compile(checkpointer=checkpointer)
