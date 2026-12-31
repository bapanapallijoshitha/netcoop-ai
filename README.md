# NetCoop AI

Finds the likely cause of a network fault and explains why. Built for TechZephyr 4.0 at IIT Bhubaneswar.

Separate agents check telemetry, infrastructure and connectivity, plus an episodic memory search over past incidents. A correlation step combines their findings and can answer `inconclusive` when evidence is weak or near-tied. Fixes are only simulated; nothing changes on a real network.

No external API keys are required.

## Run

```bash
pip install -r requirements.txt
uvicorn backend.main:app --port 8000
```

Open `http://localhost:8000` for the web dashboard.

Other entry points seen in the repo:

- `python demo.py` runs a 5-part walkthrough (link congestion, legacy schema 0.9 adaptation, conflict resolution, live host/gateway telemetry, simulated remediation).
- `python -m backend.mcp_server` starts the MCP stdio server.
- `python external_agent.py` runs a standalone external agent client.
- `docker compose up --build` builds and starts the container (`docker-compose.yml` sets a placeholder `NETCOOP_SECRET`; replace it before any shared deployment).

## Tests and synthetic benchmark

```bash
python -m pytest -q
python benchmark.py --hard --runs 40
```

Last run on this repo:

- `python -m pytest -q`: 258 passed (2 deprecation warnings).
- `python demo.py`: 5/5 checks passed.
- `python benchmark.py --hard --runs 40` (synthetic scenarios with random noise and dropped fields, 280 runs per tier):
  - Moderate noise (+/-30%, no drops): 100.0% (280/280), mean confidence correct 0.867, wrong 0.000
  - High noise (+/-50%, no drops): 97.1% (272/280), mean confidence correct 0.851, wrong 0.476
  - Severe stress (+/-40% noise, 20% fields dropped): 93.2% (261/280), mean confidence correct 0.829, wrong 0.462 (14 of 19 non-matches returned `inconclusive`)

These numbers are on synthetic data only and vary slightly across runs because noise and dropouts are random. Results on real networks are unknown. See [docs/BENCHMARK.md](docs/BENCHMARK.md) for the confusion matrix.

## Main API routes

- `GET /api/health`
- `GET /api/scenarios`
- `POST /api/diagnose`
- `GET /api/diagnose/stream` and `POST /api/diagnose/stream` (SSE)
- `WebSocket /api/stream`
- `GET /api/agents` and `POST /api/agents/register`
- `GET /api/schema`
- `GET /api/real-telemetry` and `POST /api/probe`
- `POST /api/remediate`
- `GET /api/topology`
- `GET /api/memory/matches`
- `GET /api/benchmark`

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/PROTOCOL.md](docs/PROTOCOL.md).

## License

No license file is included yet.
