"""API REST: encola tareas, informa su estado y recibe las aprobaciones humanas."""

import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, HTTPException, Request, status
from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from app import config
from app.graph import construir_grafo
from app.jobs import Estado, RepositorioJobs
from app.observability import cerrar_trazas, iniciar_trazas
from app.worker import Worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


@asynccontextmanager
async def recursos_redis():
    """Cliente para el estado de los jobs y checkpointer de LangGraph, ambos en Redis."""
    redis = Redis.from_url(config.REDIS_URL, decode_responses=True)
    try:
        await redis.ping()
        async with AsyncRedisSaver.from_conn_string(config.REDIS_URL) as checkpointer:
            await checkpointer.asetup()  # crea los índices (requiere RedisJSON y RediSearch)
            yield redis, checkpointer
    finally:
        await redis.aclose()


def crear_app(recursos=recursos_redis, llm=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        iniciar_trazas()
        async with recursos() as (redis, checkpointer):
            jobs = RepositorioJobs(redis)
            if cantidad := await jobs.fallar_huerfanos():
                log.warning("%d job(s) huérfanos marcados como FAILED", cantidad)
            worker = Worker(construir_grafo(redis, checkpointer, llm), jobs)
            app.state.jobs, app.state.worker = jobs, worker
            try:
                yield
            finally:
                await worker.cerrar()
                cerrar_trazas()

    app = FastAPI(title="API multi-agente", version="1.0.0", lifespan=lifespan)
    app.include_router(rutas)
    return app


class NuevaTarea(BaseModel):
    task: str = Field(min_length=3, max_length=2000, description="Consulta para el equipo de agentes.")


class Decision(BaseModel):
    approved: bool = Field(description="true publica el informe; false lo descarta.")
    approver: str = Field(min_length=1, max_length=100)
    comment: str = Field(default="", max_length=1000)


rutas = APIRouter()


async def _buscar(request: Request, job_id: str) -> dict:
    job = await request.app.state.jobs.obtener(job_id)
    if job is None:
        raise HTTPException(404, "No existe un job con ese id.")
    return job


@rutas.post("/tasks", status_code=status.HTTP_202_ACCEPTED)
async def crear_tarea(cuerpo: NuevaTarea, request: Request):
    job_id = await request.app.state.jobs.crear(cuerpo.task)
    request.app.state.worker.encolar(job_id, cuerpo.task)
    return {"job_id": job_id, "status": Estado.PENDING, "status_url": f"/tasks/{job_id}"}


@rutas.get("/tasks/{job_id}")
async def ver_tarea(job_id: str, request: Request):
    return await _buscar(request, job_id)


@rutas.post("/tasks/{job_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def aprobar_tarea(job_id: str, cuerpo: Decision, request: Request):
    await _buscar(request, job_id)
    if not await request.app.state.jobs.reclamar_aprobacion(job_id):
        raise HTTPException(409, "El job no está esperando aprobación.")
    request.app.state.worker.reanudar(job_id, {
        "aprobado": cuerpo.approved, "aprobador": cuerpo.approver, "comentario": cuerpo.comment,
    })
    return {"job_id": job_id, "status": Estado.PENDING, "approved": cuerpo.approved}


app = crear_app()
