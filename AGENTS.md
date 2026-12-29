# Agent Instructions & Workflow Protocol — homelab-agent

## Development Status & Code Principles
- **Active 'Dev' Stage**: We are in active development on the `dev` branch; `main` receives the releases. The maintainer runs one live instance of `dev`, which acts as the real test environment (see "This repository and the installation").
- **Clean Architecture & No Legacy Code**: Focus on high-quality, modern, well-structured code. **Avoid legacy code or backward-compatibility layers when they are not strictly necessary**. Do not accumulate obsolete shims or technical debt.
- **Settings changeable from the Web UI** (maintainer, 2026-11-27): when possible, a setting is changed from the Web UI while the service runs, with `backend/.env` as the base value field by field; settings that need a restart say so in the UI. Only bootstrap and protection settings stay `.env`-only (API key, CORS, paths). A new setting is classified in [docs/settings/RUNTIME_SETTINGS_DESIGN.md](docs/settings/RUNTIME_SETTINGS_DESIGN.md#2-inventario) when it is added.
- **Decisions by the model, not by hard-coded keywords** (maintainer, 2026-12-06): when the code has to understand what a request or a text means (intent, topic, whether it asks for X, whether a text reveals Y), it asks the model, not a regex or a list of keywords. Keyword lists ignore context, other languages and new words (ISS-59: "tool" + "elenco" answered with the tool catalog). Regexes and exact matching stay where they are the right tool: parsing a fixed format (URLs, ids, dates, command syntax, structured error fields), security checks that must be deterministic, and fast paths whose miss costs nothing. When a model call replaces a heuristic, it fails safe (the conservative outcome when the call fails) and has a test with a fake model. Existing keyword heuristics are debt to remove when their area is touched.
- **Breaking Changes Allowed**: Breaking changes are completely permitted whenever they improve code quality, simplicity, or system architecture. You are free to modify contracts, re-deploy services, rebuild containers, and completely wipe/reset legacy databases (e.g. SQLite databases) without hesitation in Dev.

## This repository and the installation
This repository describes the software, not the place where it runs. Keep it that way:

- **No addresses, host names or container ids of a real installation** in code, configuration, scripts, CI or instructions. Service addresses are settings: they are read from `backend/.env`, documented in `backend/.env.example` with placeholder values, and their defaults in `backend/app/core/config.py` are neutral (`localhost`, or empty meaning "feature off"). `backend/tests/test_config_defaults.py` fails if a default points at a private network.
- **Routes refuse guests by default.** A route open to a guest uses `any_caller` or `signed_in` and is added to the list in `backend/tests/test_guest.py`. Anything a guest's turn can do is decided on the server (`docs/users/U3_GUEST_CONTRACT.md`).
- **The text of a button is never the user's words** (`app/ui/choices.py`): no path sends it back as `input`.
- **Addresses found on the web are opened only with `search_security.public_session` or `network.fetch`**, which refuse the local network at connection time. Never `requests.get` on them.
- **Tests, eval cases, prompts and UI examples use invented values.** They must pass on a machine that has never seen the maintainer's network. Files that hold such examples are listed in `.env-specific-allow`.
- **Instructions that are true for one installation only** (where the live instance runs, its URL, how to reach its shell) live in `AGENTS.local.md` in the repo root. That file is gitignored and optional. Read it if it exists. If it does not, do the local steps of the workflow below and skip the ones marked *live instance*.

## Available Diagnostic & Testing Tools
- **Local**: `make test` (pytest + Vitest), `make lint` (ruff + oxlint), `make test-container` (pytest in the isolated test image).
- **Live instance** (needs `AGENTS.local.md`): a shell and the container logs on the machine that runs the stack; REST and SSE endpoints under `/v1/...`; the web UI, to drive with a browser subagent (click elements, send chat prompts, verify rendering, streaming and responsive layout end-to-end).

## End-to-End Development & Verification Workflow
1. **Local Modification**: Implement changes cleanly in this repository on the `dev` branch.
2. **Local Validation**: `make test` (pytest + Vitest), `make lint` (ruff + oxlint), and frontend build (`npm run build`). Recreate the backend venv with `make venv` (Python 3.12, same as Docker/CI).
3. **Push to Remote**: `git push origin dev`
4. **Deploy & Rebuild** (*live instance*; run in the checkout directory on that machine):
   - Pull updated branch: `git pull origin dev`
   - If the change adds or renames a setting, add it to `backend/.env` there before restarting.
   - Restart or rebuild services:
     - Backend code change: `docker compose -f docker-compose.prod.yml restart backend`
     - Backend dependencies/Dockerfile: `docker compose -f docker-compose.prod.yml up -d --build backend`
     - Frontend code change: `docker compose -f docker-compose.prod.yml up -d --build --no-deps frontend` (`--no-deps`: otherwise compose also recreates `backend` when its image changed, resetting the active model to the `.env` default)
     - Database reset / breaking change: wipe legacy SQLite db if required and restart containers.
5. **In-Container Test Execution** (*live instance*, or any machine with Docker):
   - Run tests in the isolated `backend-test` container (test image target, `/data` on tmpfs, never the production volume):
     `docker compose -f docker-compose.prod.yml run --rm --build backend-test`
   - Pass pytest args after the service name (e.g. `... run --rm backend-test tests/test_x.py -q`; live tests: `... run --rm backend-test -m live`).
   - Never run `pytest` inside `agent-backend`: it has no test dependencies and its `/data` is the production data.
6. **Live API Testing** (*live instance*):
   - Verify health and target endpoints: `curl -s http://localhost:8090/v1/health` on the machine that runs the stack.
7. **Live UI Verification (Browser Subagent)** (*live instance*):
   - Launch `browser_subagent` to test the web UI at the URL given in `AGENTS.local.md`.
   - Test user workflows, modals, buttons, SSE streaming, and visual layout.
8. **Feedback Loop & Resolution**:
   - If bugs, regressions, or UI flaws are found: diagnose root cause, fix code locally, push, update the live instance, and re-test until fixed.
   - If severe or critical issues arise, compile a detailed diagnostic report before proceeding.
