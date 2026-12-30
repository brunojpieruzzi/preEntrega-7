"""Configuración leída del entorno (.env en la raíz del repo)."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[1]
load_dotenv(RAIZ / ".env")

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
PHOENIX_ENDPOINT = os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
PHOENIX_PROJECT = os.getenv("PHOENIX_PROJECT_NAME", "pre-entrega-7")
TRAZAS_ACTIVAS = os.getenv("TRACING_ENABLED", "true").lower() == "true"
MAX_CONCURRENCIA = int(os.getenv("MAX_CONCURRENT_JOBS", "5"))
TIMEOUT_JOB = float(os.getenv("JOB_TIMEOUT_SECONDS", "300"))
