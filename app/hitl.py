"""Human-in-the-loop: detección de tareas críticas, pausa del grafo y efecto secundario.

Una tarea es crítica cuando pide una acción con efectos secundarios (publicar, enviar o
notificar el informe). La regla es determinista a propósito: que haga falta aprobación
humana no puede depender de lo que opine el LLM.

El endpoint `POST /tasks/{id}/approve` (en `app/main.py`) reanuda el grafo con la decisión.
"""

import json
import re
from datetime import datetime, timezone

from langgraph.types import interrupt

from app.state import State

PATRON_CRITICO = re.compile(
    r"\b(public(a|á|ar|alo|arlo|ación|acion|uen|ue)\w*|env[ií](a|á|ar|alo|arlo|e|en)\w*"
    r"|notific\w+|mand(a|á|ar|alo|arlo|e|en)\w*|publish\w*|send\w*)\b",
    re.IGNORECASE,
)

PREFIJO_INFORME = "informe:"


def detectar_criticidad(tarea: str) -> str | None:
    """Devuelve el motivo por el que la tarea necesita aprobación, o None."""
    hallazgo = PATRON_CRITICO.search(tarea)
    if not hallazgo:
        return None
    return f"La tarea pide una acción con efectos secundarios: «{hallazgo.group(0)}»."


async def nodo_aprobacion(state: State) -> dict:
    # `interrupt` guarda el checkpoint y detiene el grafo. Al reanudar con
    # Command(resume=...), el nodo vuelve a empezar y `interrupt` devuelve la decisión,
    # por eso antes de él no puede haber ningún efecto secundario.
    decision = interrupt({
        "motivo": state["motivo_critico"],
        "accion": "publicar_informe",
        "borrador": state["messages"][-1].text,
    })
    return {"aprobacion": decision}


def enrutar_aprobacion(state: State) -> str:
    return "publicar" if state["aprobacion"]["aprobado"] else "__end__"


def crear_nodo_publicar(redis):
    """La herramienta con efectos secundarios: publica el informe en Redis."""

    async def publicar(state: State, config) -> dict:
        job_id = config["configurable"]["thread_id"]
        # NX: si el nodo se reejecuta tras una falla, no publica dos veces.
        await redis.set(
            f"{PREFIJO_INFORME}{job_id}",
            json.dumps({
                "contenido": state["messages"][-1].text,
                "aprobado_por": state["aprobacion"].get("aprobador"),
                "publicado_en": datetime.now(timezone.utc).isoformat(),
            }, ensure_ascii=False),
            nx=True,
        )
        return {"publicado": True}

    return publicar
