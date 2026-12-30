"""Estado de los trabajos en Redis: un hash `job:{id}` por trabajo."""

import json
import uuid
from datetime import datetime, timezone
from enum import StrEnum

PREFIJO = "job:"
ACTIVOS = "jobs:activos"  # ids en PENDING o RUNNING


class Estado(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    DONE = "DONE"
    FAILED = "FAILED"


# Comparar y cambiar de forma atómica: dos aprobaciones simultáneas no reanudan dos veces.
_RECLAMAR = """
if redis.call('HGET', KEYS[1], 'status') ~= ARGV[1] then return 0 end
redis.call('HSET', KEYS[1], 'status', ARGV[2], 'updated_at', ARGV[3])
redis.call('SADD', KEYS[2], ARGV[4])
return 1
"""


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat()


class RepositorioJobs:
    def __init__(self, redis):
        self.redis = redis

    async def crear(self, tarea: str) -> str:
        job_id = uuid.uuid4().hex
        ahora = _ahora()
        async with self.redis.pipeline(transaction=True) as p:
            p.hset(PREFIJO + job_id, mapping={
                "status": Estado.PENDING, "task": tarea, "created_at": ahora, "updated_at": ahora,
            })
            p.sadd(ACTIVOS, job_id)
            await p.execute()
        return job_id

    async def actualizar(self, job_id: str, estado: Estado, **campos) -> None:
        datos = {"status": estado, "updated_at": _ahora()}
        datos |= {k: json.dumps(v, ensure_ascii=False) for k, v in campos.items()}
        async with self.redis.pipeline(transaction=True) as p:
            p.hset(PREFIJO + job_id, mapping=datos)
            if estado in (Estado.PENDING, Estado.RUNNING):
                p.sadd(ACTIVOS, job_id)
            else:
                p.srem(ACTIVOS, job_id)
            await p.execute()

    async def obtener(self, job_id: str) -> dict | None:
        datos = await self.redis.hgetall(PREFIJO + job_id)
        if not datos:
            return None
        for campo in ("result", "error", "pending_approval"):
            if campo in datos:
                datos[campo] = json.loads(datos[campo])
        if datos["status"] != Estado.WAITING_APPROVAL:
            datos.pop("pending_approval", None)
        return {"job_id": job_id, **datos}

    async def reclamar_aprobacion(self, job_id: str) -> bool:
        return bool(await self.redis.eval(
            _RECLAMAR, 2, PREFIJO + job_id, ACTIVOS,
            Estado.WAITING_APPROVAL, Estado.PENDING, _ahora(), job_id,
        ))

    async def fallar_huerfanos(self) -> int:
        """Tras un reinicio, nadie está ejecutando los jobs activos: pasan a FAILED."""
        huerfanos = await self.redis.smembers(ACTIVOS)
        for job_id in huerfanos:
            await self.actualizar(job_id, Estado.FAILED, error="El servidor se reinició durante la ejecución.")
        return len(huerfanos)
