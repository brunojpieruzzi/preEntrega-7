"""Trazas hacia Arize Phoenix con OpenInference.

`LangChainInstrumentor` cubre nodos del grafo, llamadas al LLM (con tokens de entrada y
salida, de los que Phoenix calcula el costo) y herramientas, sin decorar cada función.
"""

import logging
from contextlib import nullcontext

from app import config

log = logging.getLogger(__name__)
_proveedor = None


def iniciar_trazas() -> None:
    global _proveedor
    if not config.TRAZAS_ACTIVAS or _proveedor is not None:
        return
    from openinference.instrumentation.langchain import LangChainInstrumentor
    from phoenix.otel import register

    _proveedor = register(
        project_name=config.PHOENIX_PROJECT,
        endpoint=f"{config.PHOENIX_ENDPOINT.rstrip('/')}/v1/traces",
        batch=True,  # exporta en segundo plano: no frena el event loop
        set_global_tracer_provider=False,
        verbose=False,
    )
    LangChainInstrumentor().instrument(tracer_provider=_proveedor)
    log.info("Trazas hacia Phoenix en %s (proyecto %s)", config.PHOENIX_ENDPOINT, config.PHOENIX_PROJECT)


def cerrar_trazas() -> None:
    if _proveedor is not None:
        _proveedor.shutdown()


def contexto_de_traza(job_id: str, fase: str):
    """Etiqueta los spans de un job: en Phoenix se agrupan como una sesión."""
    if _proveedor is None:
        return nullcontext()
    from openinference.instrumentation import using_attributes

    return using_attributes(session_id=job_id, metadata={"job_id": job_id, "fase": fase})
