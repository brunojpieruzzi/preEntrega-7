# API de producción del orquestador multi-agente

Pre-entrega 7. API REST asíncrona (**FastAPI**) sobre el orquestador con Supervisor del
Módulo 6 (**LangGraph**), con estado y checkpoints en **Redis**, trazas en **Arize Phoenix**
y aprobación humana (**HITL**) para las tareas críticas.

## Arquitectura

```mermaid
graph LR
    C[Cliente] -->|POST /tasks| API[FastAPI]
    API -->|job_id 202| C
    API -->|asyncio task| W[Worker]
    W --> G[Grafo LangGraph]
    W -->|estado| R[(Redis)]
    G -->|checkpoints| R
    G -->|spans OTLP| P[Phoenix]
```

```mermaid
graph TD
    START --> supervisor
    supervisor -.-> investigador --> supervisor
    supervisor -.-> analista --> supervisor
    supervisor -.-> sintesis
    sintesis -.->|no crítica| FIN
    sintesis -.->|crítica| aprobacion["aprobacion (interrupt)"]
    aprobacion -.->|aprobada| publicar --> FIN
    aprobacion -.->|rechazada| FIN
```

## Estados de un job

| Estado | Significado |
|---|---|
| `PENDING` | Encolado, esperando cupo |
| `RUNNING` | El grafo se está ejecutando |
| `WAITING_APPROVAL` | Pausado hasta que una persona apruebe o rechace |
| `DONE` | Terminado (`result.publicado` indica si se ejecutó el efecto secundario) |
| `FAILED` | Excepción, timeout o reinicio del servidor (`error` explica cuál) |

| Endpoint | Descripción |
|---|---|
| `POST /tasks` | `{"task": "..."}`. Responde `202` con el `job_id` sin esperar al agente |
| `GET /tasks/{id}` | Estado, resultado, error o borrador pendiente de aprobación |
| `POST /tasks/{id}/approve` | `{"approved": true, "approver": "...", "comment": ""}`. `409` si no está en pausa |

## Cómo levantarlo

Se necesita una API key de Anthropic (u OpenAI) y **Redis 8+ o Redis Stack**:
`RedisSaver` usa los módulos RedisJSON y RediSearch, así que un Redis anterior a 8 no alcanza.

```powershell
git clone https://github.com/brunojpieruzzi/preEntrega-7.git
```

```powershell
cd preEntrega-7
```

```powershell
Copy-Item .env.example .env
```

Completá `ANTHROPIC_API_KEY` en `.env`.

### Opción A: Docker Compose (Redis + Phoenix + API)

```powershell
docker compose up --build
```

### Opción B: sin Docker

Usá un Redis que ya tengas (por ejemplo, la base gratuita de Redis Cloud) poniendo su URL en
`REDIS_URL` (solo la URL `redis://...`, sin el `redis-cli -u` que muestra Redis Cloud). Requiere Python 3.12.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
pip install -r requirements.txt
```

En una terminal, Phoenix:

```powershell
phoenix serve
```

En otra, la API (un solo proceso, ver [Límites](#límites)):

```powershell
uvicorn app.main:app --port 8000
```

API en `http://localhost:8000/docs`, trazas en `http://localhost:6006`.

## Probar las 5 peticiones concurrentes

```powershell
python scripts/carga.py
```

Encola 5 consultas a la vez, hace polling hasta que todas terminan y muestra los tiempos.
Con Docker Compose podés correrlo desde el host (necesita `httpx`).

## Probar el Human-in-the-loop

Una tarea es crítica si pide **publicar, enviar o notificar** el informe. La regla está en
[`app/hitl.py`](app/hitl.py) y es determinista: no depende del LLM.

```powershell
$job = Invoke-RestMethod -Method Post http://localhost:8000/tasks -ContentType 'application/json; charset=utf-8' -Body '{"task": "Calculate Andina Movilidad market share in 2024 and publish the report"}'
```

```powershell
Invoke-RestMethod "http://localhost:8000/tasks/$($job.job_id)"
```

Cuando el estado sea `WAITING_APPROVAL`:

```powershell
Invoke-RestMethod -Method Post "http://localhost:8000/tasks/$($job.job_id)/approve" -ContentType 'application/json' -Body '{"approved": true, "approver": "bruno"}'
```

El grafo se reanuda desde el checkpoint guardado en Redis (incluso si la API se reinició
mientras esperaba) y publica el informe en la clave `informe:{job_id}`.

## Observabilidad

[`app/observability.py`](app/observability.py) registra el exportador de Phoenix y activa
`LangChainInstrumentor` (OpenInference): cada ejecución genera una traza con los nodos del
grafo, las llamadas al LLM con sus tokens y las herramientas. Phoenix calcula el costo a
partir de esos tokens. Los spans de un mismo job comparten `session_id = job_id`.

## Resultados de la prueba de carga

5 peticiones concurrentes, `claude-sonnet-5-5`, Redis Cloud 8.8 y Phoenix local. Las 5 terminaron en `DONE`.

| Métrica | Valor |
|---|---|
| Latencia p50 / p95 por traza | 33,2 s / 36,0 s |
| Costo por ejecución | 0,06 a 0,07 USD (promedio 0,066) |
| Costo total de la corrida | 0,33 USD |
| Tokens totales | 92.056 |

| Nodo | Llamadas al LLM | Tokens | Tiempo de LLM acumulado | Costo |
|---|---|---|---|---|
| `supervisor` | 15 | 32.691 | 56,1 s | 0,113 USD |
| `analista` | 10 | 26.622 | 51,4 s | 0,095 USD |
| `investigador` | 10 | 21.832 | 34,7 s | 0,079 USD |
| `sintesis` | 5 | 10.911 | 17,9 s | 0,042 USD |

El `supervisor` es el nodo que más tokens y tiempo consume (alrededor de un tercio): se llama
antes de cada delegación y recibe todos los aportes acumulados. Para bajar costo y latencia,
lo primero sería usar un modelo más chico para el ruteo.

![Trazas de las 5 peticiones](screenshots/01_trazas_5_concurrentes.png)
![Detalle de una traza](screenshots/02_traza_detalle.png)
![Latencia p95](screenshots/03_latencia_p95.png)
![Costo por ejecución](screenshots/04_costo_por_ejecucion.png)
![Reanudación tras la aprobación humana](screenshots/05_hitl_reanudacion.png)

## Tests

```powershell
pytest -q
```

Usan un LLM guionado y Redis en memoria: no requieren API key, Redis ni Phoenix.

## Estructura

```
app/
  main.py            FastAPI: endpoints y ciclo de vida
  worker.py          ejecución en segundo plano y manejo de errores
  jobs.py            estado de los jobs en Redis
  graph.py           grafo del M6 + aprobación + checkpointer
  hitl.py            criterio de criticidad, interrupt y publicación
  observability.py   Arize Phoenix + OpenInference
  agents/            supervisor, investigador y analista (M6)
scripts/carga.py     5 peticiones concurrentes
tests/               API, HITL, fallas y concurrencia
screenshots/         evidencia del dashboard
data/corpus.json     datos ficticios de ejemplo
```

## Límites

- El worker corre dentro del proceso de la API. Con varios procesos haría falta una cola
  externa (Arq o Celery): al arrancar, un proceso marcaría como `FAILED` los jobs de otro.
- Un job en `RUNNING` cuando el servidor se cae no se retoma: pasa a `FAILED`.
- La API no tiene autenticación: cualquiera que llegue a ella puede aprobar.
