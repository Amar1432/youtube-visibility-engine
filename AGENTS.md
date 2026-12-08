# Working on YouTube Visibility Engine

## Project context

The private MVP serves one admin. Follow the [approved SaaS requirements](SAAS_PRD.md) and [SaaS delivery plan](SAAS_TASKS.md) for the conversion. [PRD.md](PRD.md) records the baseline. Keep public registration closed during migration. Resolve private data, jobs and integration credentials through the owning workspace.

Monitoring and drafting must work without OAuth. Publishing starts disabled, and optional opt-in Auto-comment and Auto-like toggles default to disabled and only run when Google OAuth publishing is enabled. Web approval records the exact text and requires a separate Publish confirmation; approving via a verified Approve button in the paired private Telegram chat also auto-schedules publishing when Google OAuth publishing is enabled (or leaves the draft approved otherwise).

## Engineering guidelines

- Follow the stack in PRD §7 and the 1 GB VM design in §8. Use PostgreSQL for durable work, one API worker and one scheduler. Keep the frontend statically exportable.
- Prefer readable implementations that reuse existing code. Avoid speculative abstractions, premature optimization, new infrastructure and unrelated refactoring.
- Handle invalid input, repeated deliveries, concurrent decisions and partial failures. Test important state transitions, especially those that can cause a duplicate or unauthorized post.
- Keep secrets out of source control, logs, test fixtures and browser bundles. Use placeholders in configuration examples.

## Development workflow

1. Read this file and the relevant PRD sections.
2. Read the current progress and completion criteria in [TASKS.md](TASKS.md).
3. Select the requested task or milestone and check its dependencies.
4. Inspect existing implementations before adding code.
5. Implement the smallest change that meets the criteria.
6. Run the relevant configured tests, lint and build checks.
7. Fix failures introduced by the change and rerun those checks.
8. Update TASKS.md with verified progress and unresolved blockers.
9. Summarize the change, verification and remaining issues.

## Documentation rules

Keep documentation concise and current. Update README.md when setup or execution changes. Add another document only when it provides significant value. Refer to code, configuration and generated API docs for details they already capture. Obtain user approval before changing product requirements.

## Project commands

Run from `backend/`:
- Install dependencies: `uv sync`
- Run migrations: `uv run alembic upgrade head`
- Create/verify single admin: `PYTHONPATH=. uv run python -m app.setup_admin`
- Run API locally: `uv run uvicorn app.main:app --reload`
- Run tests: `PYTHONPATH=. uv run pytest -v`
- Run linter: `uv run ruff check app tests`

Run from `frontend/`:
- Install dependencies: `bun install`
- Run linter: `bun run lint`
- Build static export: `bun run build`
