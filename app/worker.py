"""Worker asíncrono: corre el grafo en segundo plano y refleja cada estado en Redis."""

import asyncio
import logging

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from app import config
from app.hitl import detectar_criticidad
from app.jobs import Estado, RepositorioJobs
from app.observability import contexto_de_traza

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, grafo, jobs: RepositorioJobs,
                 concurrencia: int = config.MAX_CONCURRENCIA, timeout: float = config.TIMEOUT_JOB):
        self.grafo = grafo
        self.jobs = jobs
        self.timeout = timeout
        self._cupo = asyncio.Semaphore(concurrencia)
        self._tareas: set[asyncio.Task] = set()  # referencias: evita que el GC las cancele

    def encolar(self, job_id: str, tarea: str) -> None:
        entrada = {"messages": [HumanMessage(tarea)], "motivo_critico": detectar_criticidad(tarea)}
        self._lanzar(job_id, entrada, "ejecucion")

    def reanudar(self, job_id: str, decision: dict) -> None:
        self._lanzar(job_id, Command(resume=decision), "reanudacion")

    def _lanzar(self, job_id: str, entrada, fase: str) -> None:
        tarea = asyncio.create_task(self._ejecutar(job_id, entrada, fase))
        self._tareas.add(tarea)
        tarea.add_done_callback(self._tareas.discard)

    async def _ejecutar(self, job_id: str, entrada, fase: str) -> None:
        try:
            async with self._cupo:
                await self.jobs.actualizar(job_id, Estado.RUNNING)
                config_grafo = {"configurable": {"thread_id": job_id}, "recursion_limit": 25,
                                "run_name": "orquestador"}
                with contexto_de_traza(job_id, fase):
                    final = await asyncio.wait_for(
                        self.grafo.ainvoke(entrada, config_grafo), self.timeout)
            await self._registrar(job_id, final)
        except asyncio.CancelledError:
            await self.jobs.actualizar(job_id, Estado.FAILED, error="Ejecución cancelada: el servidor se apagó.")
            raise
        except Exception as error:  # cualquier falla debe cortar el polling del cliente
            log.exception("Job %s falló", job_id)
            detalle = f"Superó el límite de {self.timeout:g} s." if isinstance(error, TimeoutError) \
                else f"{type(error).__name__}: {error}"
            await self.jobs.actualizar(job_id, Estado.FAILED, error=detalle)

    async def _registrar(self, job_id: str, final: dict) -> None:
        if pausas := final.get("__interrupt__"):
            await self.jobs.actualizar(job_id, Estado.WAITING_APPROVAL, pending_approval=pausas[0].value)
            return
        aprobacion = final.get("aprobacion")
        await self.jobs.actualizar(job_id, Estado.DONE, result={
            "respuesta": final["messages"][-1].text,
            "publicado": bool(final.get("publicado")),
            "aprobacion": aprobacion,
            "delegacion": [d["destino"] for d in final["decisiones"]],
        })

    async def cerrar(self) -> None:
        for tarea in list(self._tareas):
            tarea.cancel()
        await asyncio.gather(*self._tareas, return_exceptions=True)
