"""Tests de la API con LLM guionado y Redis en memoria (fakeredis + InMemorySaver)."""

import asyncio
from contextlib import asynccontextmanager

import fakeredis
import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app.hitl import detectar_criticidad
from app.jobs import Estado, RepositorioJobs
from app.main import crear_app
from tests.guion import LLMGuionado

config.TRAZAS_ACTIVAS = False


@asynccontextmanager
async def api(llm=None):
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)

    @asynccontextmanager
    async def recursos():
        yield redis, InMemorySaver()

    app = crear_app(recursos, llm or LLMGuionado())
    async with app.router.lifespan_context(app):
        transporte = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://test") as cliente:
            yield cliente, redis, app


async def esperar(cliente, job_id, *estados):
    for _ in range(500):
        job = (await cliente.get(f"/tasks/{job_id}")).json()
        if job["status"] in estados:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"el job quedó en {job['status']}")


async def crear(cliente, tarea):
    respuesta = await cliente.post("/tasks", json={"task": tarea})
    assert respuesta.status_code == 202
    return respuesta.json()["job_id"]


async def test_encola_sin_bloquear():
    async with api(LLMGuionado(demora=0.3)) as (cliente, _, _):
        job_id = await crear(cliente, "cuota de Andina en 2024")
        assert (await cliente.get(f"/tasks/{job_id}")).json()["status"] in ("PENDING", "RUNNING")
        job = await esperar(cliente, job_id, "DONE")
        assert job["result"]["respuesta"] == "informe final"
        assert job["result"]["delegacion"] == ["investigador", "analista", "sintesis"]


async def test_cinco_concurrentes():
    async with api(LLMGuionado(demora=0.05)) as (cliente, _, _):
        ids = await asyncio.gather(*(crear(cliente, f"consulta {i}") for i in range(5)))
        for job_id in ids:
            await esperar(cliente, job_id, "DONE")


async def test_error_pasa_a_failed():
    async with api(LLMGuionado(falla=True)) as (cliente, _, _):
        job = await esperar(cliente, await crear(cliente, "cuota de Andina"), "FAILED", "DONE")
        assert job["status"] == "FAILED"
        assert "proveedor caído" in job["error"]


async def test_timeout_pasa_a_failed():
    async with api(LLMGuionado(demora=1)) as (cliente, _, app):
        app.state.worker.timeout = 0.05
        job = await esperar(cliente, await crear(cliente, "cuota de Andina"), "FAILED", "DONE")
        assert "límite" in job["error"]


@pytest.mark.parametrize("aprobado", [True, False])
async def test_hitl(aprobado):
    async with api() as (cliente, redis, _):
        job_id = await crear(cliente, "Calculá la cuota de Andina y publicá el informe")
        job = await esperar(cliente, job_id, "WAITING_APPROVAL", "DONE", "FAILED")
        assert job["status"] == "WAITING_APPROVAL"
        assert job["pending_approval"]["borrador"] == "informe final"
        assert await redis.get(f"informe:{job_id}") is None  # nada se publica antes

        cuerpo = {"approved": aprobado, "approver": "ana"}
        primera, segunda = await asyncio.gather(
            cliente.post(f"/tasks/{job_id}/approve", json=cuerpo),
            cliente.post(f"/tasks/{job_id}/approve", json=cuerpo),
        )
        assert sorted([primera.status_code, segunda.status_code]) == [202, 409]

        job = await esperar(cliente, job_id, "DONE", "FAILED")
        assert job["status"] == "DONE"
        assert job["result"]["publicado"] is aprobado
        assert (await redis.get(f"informe:{job_id}") is not None) is aprobado
        assert "pending_approval" not in job


async def test_job_inexistente():
    async with api() as (cliente, _, _):
        assert (await cliente.get("/tasks/nada")).status_code == 404
        cuerpo = {"approved": True, "approver": "ana"}
        assert (await cliente.post("/tasks/nada/approve", json=cuerpo)).status_code == 404


async def test_huerfanos_pasan_a_failed():
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    jobs = RepositorioJobs(redis)
    job_id = await jobs.crear("quedó a medias")
    await jobs.actualizar(job_id, Estado.RUNNING)
    assert await jobs.fallar_huerfanos() == 1
    assert (await jobs.obtener(job_id))["status"] == "FAILED"


@pytest.mark.parametrize("tarea,critica", [
    ("Publicá el informe", True), ("enviá el resumen al equipo", True), ("Mandalo por mail", True),
    ("notificá a finanzas", True), ("¿Cuál fue la cuota de mercado pública?", False),
    ("¿Cuánta demanda hubo en 2024?", False), ("Calculá el CAGR de Andina", False),
])
def test_criticidad(tarea, critica):
    assert (detectar_criticidad(tarea) is not None) is critica
