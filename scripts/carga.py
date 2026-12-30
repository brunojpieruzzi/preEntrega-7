"""Lanza 5 peticiones concurrentes contra la API y espera a que terminen.

    python scripts/carga.py [--url http://localhost:8000]
"""

import argparse
import asyncio
import sys
import time

import httpx

TAREAS = [
    "Calculá el crecimiento anual compuesto de las ventas de Andina Movilidad entre 2022 y 2024.",
    "¿Qué cuota de mercado regional tuvo Andina Movilidad en 2024?",
    "¿Qué cuota de mercado regional tuvo Pampa Electric en 2024?",
    "¿Cuánto variaron los ingresos de Pampa Electric entre 2022 y 2024?",
    "¿Cuánto creció el mercado regional de vehículos eléctricos entre 2022 y 2024?",
]
FINALES = {"DONE", "FAILED", "WAITING_APPROVAL"}


async def seguir(cliente: httpx.AsyncClient, tarea: str, inicio: float) -> str:
    respuesta = await cliente.post("/tasks", json={"task": tarea})
    respuesta.raise_for_status()
    job_id = respuesta.json()["job_id"]
    print(f"[{time.perf_counter() - inicio:6.2f}s] encolado {job_id}")
    while time.perf_counter() - inicio < 600:
        job = (await cliente.get(f"/tasks/{job_id}")).json()
        if job["status"] in FINALES:
            print(f"[{time.perf_counter() - inicio:6.2f}s] {job['status']:6} {job_id} {job.get('error', '')}")
            return job["status"]
        await asyncio.sleep(1)
    return "TIMEOUT"


async def main(url: str) -> None:
    async with httpx.AsyncClient(base_url=url, timeout=30) as cliente:
        inicio = time.perf_counter()
        estados = await asyncio.gather(*(seguir(cliente, t, inicio) for t in TAREAS))
    print(f"\n{estados.count('DONE')}/{len(TAREAS)} DONE en {time.perf_counter() - inicio:.1f}s")
    sys.exit(0 if estados.count("DONE") == len(TAREAS) else 1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    asyncio.run(main(parser.parse_args().url))
