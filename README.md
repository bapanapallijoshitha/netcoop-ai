# NetCoop AI

Finds the likely cause of a network fault and explains why. Built for TechZephyr 4.0 at IIT Bhubaneswar.

Separate agents check telemetry, infrastructure and connectivity, plus an episodic memory search over past incidents. A correlation step combines their findings and can answer `inconclusive` when evidence is weak or near-tied. Fixes are only simulated; nothing changes on a real network.

No external API keys are required. Message signing is off unless `NETCOOP_SECRET` is set.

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
- `docker compose up --build` builds and starts the container (`NETCOOP_SECRET` defaults to empty unless set in your environment).

## Tests and synthetic benchmark

```bash
python -m pytest -q
python benchmark.py --hard --runs 40 --seed 42
```

Last run on this repo:

- `python -m pytest -q`: 259 passed (2 deprecation warnings).
- `python demo.py`: 4/5 passed, 1 warning (step 4 prints `WARN` when the gateway ping is unreachable offline).
- `python benchmark.py --hard --runs 40 --seed 42` (synthetic scenarios with random noise and dropped fields, 280 runs per tier):
  - Moderate noise (+/-30%, no drops): 100.0% (280/280), mean confidence correct 0.863, wrong 0.000
  - High noise (+/-50%, no drops): 97.1% (272/280), mean confidence correct 0.855, wrong 0.472
  - Severe stress (+/-40% noise, 20% fields dropped): 92.1% (258/280), mean confidence correct 0.825, wrong 0.476 (15 of 22 non-matches returned `inconclusive`)

These numbers are on synthetic data only (reproducible with `--seed 42`; omitting `--seed` produces slightly different results). Results on real networks are unknown. See [docs/BENCHMARK.md](docs/BENCHMARK.md) for the confusion matrix.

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
