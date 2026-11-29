# Contributing to Cave

Thanks for your interest. Bug reports, fixes and small features are welcome.

## Before you start

- For a large change, open an issue first so we can agree on the approach.
- For a security problem, follow [SECURITY.md](SECURITY.md) instead of opening an issue.
- New transforms or generic fixes may also belong upstream in
  [khashashin/ogi](https://github.com/khashashin/ogi).

## Development setup

This is a monorepo. Run each command from the folder that owns it.

```bash
# Backend (Python 3.14, uv) — run from backend/
uv sync --extra dev
uv run uvicorn ogi.main:app --reload        # http://127.0.0.1:8000

# Frontend (Node 24, pnpm 10) — run from frontend/
pnpm install
pnpm dev                                    # http://localhost:5173
```

## Checks (same as CI)

```bash
# backend/
uv run --extra dev ruff check ogi tests
uv run --extra dev pytest -q

# frontend/
pnpm test -- --run
pnpm lint
pnpm build
```

All of them must pass before a pull request is merged.

## Pull requests

- Keep each pull request focused on one change.
- Add or update tests for behaviour changes.
- If you change the API, update `docs/API-SPEC-v1.md` and the README API guide.
- Database changes need an Alembic migration in `backend/alembic/versions/`.
- Never commit secrets, `.env` files, databases (`*.db`) or the `.ogi_secret_key` file.

## License of contributions

Cave is licensed under the [GNU AGPL v3](LICENSE). By submitting a contribution,
you agree that it is licensed under the same terms (inbound = outbound). You keep
the copyright on your work.
