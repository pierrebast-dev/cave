# OGI Agent

A visual brain for an OSINT AI agent, also usable by a human analyst.

> **Forked from [khashashin/ogi](https://github.com/khashashin/ogi)** (OpenGraph Intel),
> commit `cd95b4a`. Licensed under the **GNU AGPL v3**, like the original — see
> [LICENSE](LICENSE) and [LEGAL.md](LEGAL.md). The original README is kept in
> [docs/UPSTREAM-README.md](docs/UPSTREAM-README.md).

**Status: work in progress (step 1 of 6 — cleanup done).** The full README, with
the API guide for agents and screenshots, comes at the end of the rework.

## What changed from upstream (step 1)

- **No login, single local user.** Optional `OGI_API_TOKEN` protects the API.
- **No external infrastructure.** Redis/RQ and the separate workers are replaced
  by an in-process job runner and event bus. No Supabase.
- **SQLite by default** (zero config). PostgreSQL is optional.
- **Removed:** CLI, Transform Hub, plugin system, billing, telemetry, Google
  Analytics, sharing/members, landing pages, light theme.
- **Kept:** all 26 built-in transforms (DNS, WHOIS, certificates, hash, IP/ASN,
  geolocation, web/IOC, email, people, location), graph canvas (force, fcose,
  hierarchical, circular, grid layouts), map, timeline, graph analysis,
  AI Investigator (OpenAI, Anthropic, Gemini, Ollama), import/export.

## Quick start

```bash
docker compose up --build
```

- UI: http://localhost:3000
- API + OpenAPI docs: http://localhost:8000/docs

Both ports are bound to `127.0.0.1` only. Copy `.env.example` to `.env` to
change settings (LLM provider, API token, PostgreSQL).

### Optional PostgreSQL

```bash
# in .env: OGI_USE_SQLITE=false and OGI_RUN_DB_MIGRATIONS=true
docker compose --profile postgres up --build
```

### Local development

```bash
cd backend && uv sync --extra dev && uv run uvicorn ogi.main:app --reload
cd frontend && pnpm install && pnpm dev     # http://localhost:5173
```

## Privacy

This fork sends **no telemetry and no analytics**. Network calls only happen when
you run a transform (it contacts the public service it queries, for example
crt.sh, ip-api.com or Nominatim) or the AI Investigator (your LLM provider).
The map loads basemap tiles from CARTO/OpenStreetMap.

## Data

With Docker, the SQLite database, media files and the auto-generated
`.ogi_secret_key` (encrypts stored API keys) live in the `ogi_data` volume.
Back up the key together with the database.
