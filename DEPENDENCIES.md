# Dependencies and how to remove them

Everything is installed **inside this folder** where possible. Before working, load the project-local environment in Git Bash:

```bash
source env.sh
```

`env.sh` points uv, Python, Dapr CLI and the npm cache at `./.tools/` and puts them on `PATH` for that shell only. Nothing is added to your permanent PATH.

## Installed inside the project

| What | Where | How it got there |
|---|---|---|
| uv 0.13 (package manager) | `.tools/uv/` | `pip install --target .tools/uv uv` |
| uv download cache | `.tools/uv-cache/` | `UV_CACHE_DIR` in `env.sh` |
| Python 3.12 (uv-managed) | `.tools/python/` | `uv python install 3.12` |
| Python packages (crewai, diagrid[crewai], relate-db, networkx, fastapi, uvicorn, a2a-sdk, opentelemetry, redis, sse-starlette, python-dotenv, pytest, ruff) | `.venv/` | `uv sync` from `pyproject.toml` / `uv.lock` |
| Dapr CLI 1.19.1 | `.tools/dapr-cli/` | release zip from github.com/dapr/cli |
| Dapr runtime 1.19.3 (daprd, config.yaml, default components) | `.tools/dapr-runtime/.dapr/` | `dapr init --runtime-path .tools/dapr-runtime`; `env.sh` sets `DAPR_RUNTIME_PATH` so the CLI finds it |
| npm cache | `.tools/npm-cache/` | `npm_config_cache` in `env.sh` |
| Front-end packages: react 19, react-dom 19, vite 8, @vitejs/plugin-react, typescript, @types/*, oxlint (create-vite react-ts template; no extras) | `web/node_modules/` | `npm install` in `web/` |

## Installed outside the project (could not be avoided)

| What | Where | Why |
|---|---|---|
| Docker containers `dapr_redis`, `dapr_placement`, `dapr_scheduler`, `dapr_zipkin` + images | Docker Desktop | Created by `dapr init` |
| Python launcher shims (maybe) | `%USERPROFILE%\.local\bin\python3.12.exe` | `uv python install` may add a shim |
| Nasiko (if set up later) | Docker containers/volumes, plus its clone folder | Docker Compose |
| Pre-existing, **not** installed by us | Python 3.14, Node 22 (nvm4w), Docker Desktop, Git | Leave alone |

## Removing everything after the hackathon

Run in PowerShell from the project folder. Order matters: Dapr first (it needs Docker), then files.

```powershell
.\.tools\dapr-cli\dapr.exe uninstall --all --runtime-path "$PWD\.tools\dapr-runtime"
```
(Removes the Dapr containers and Redis/Zipkin volumes. Pass `--runtime-path`, or it looks in `%USERPROFILE%\.dapr` and misses the project copy.)

```powershell
docker rm -f dapr_redis dapr_placement dapr_scheduler dapr_zipkin
```

```powershell
docker image rm daprio/dapr redis openzipkin/zipkin
```

```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.dapr" -ErrorAction SilentlyContinue
```

```powershell
Remove-Item -Force "$env:USERPROFILE\.local\bin\python3.12.exe" -ErrorAction SilentlyContinue
```

If you set up Nasiko, from its clone folder:
```powershell
docker compose down -v --rmi all
```

Finally delete the project-local tooling (or the whole project folder):
```powershell
Remove-Item -Recurse -Force .tools, .venv, web\node_modules -ErrorAction SilentlyContinue
```

Optional: `docker system prune -a --volumes` reclaims everything unused in Docker (affects other projects too).

## Notes

- `opentelemetry-sdk` is pinned `<1.46` in `pyproject.toml`: `dapr_agents` (pulled in by `diagrid[crewai]`) imports `LoggingHandler`, which 1.46 removed; CrewAI needs >=1.42.
- `dapr init` needs host ports 50005, 50006, 58080, 59090, 6379 and 9411 free. If it fails with "ports are not available", find the holder with `Get-NetTCPConnection -LocalPort <port>`, close it, then `dapr uninstall --all --runtime-path ...` and retry.
