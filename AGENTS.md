# AGENTS

## Workflow

- Before implementation work, read `README.md` and `DESIGN.md`.
- Use the separate Docker development stack for running the app. Use
  `nix develop` and `uv` for Python dependencies and tests; run tests with
  `uv run pytest tests/ -v`.
- Keep Grimmory API integration separate from the analysis engine.
- Keep `DESIGN.md` aligned with durable architecture decisions.

## Project constraints

- Grimmory integration is read-only. Never modify Grimmory metadata or library
  files; analyze unencrypted EPUBs only.
- Store application data in the companion's own database/schema, never in
  Grimmory's schema.
- Keep credentials and tokens out of tracked files; use local secrets or
  untracked environment files.
- For headless LAN development, bind the web server to `0.0.0.0` and restrict
  access with the host firewall. Do not expose it publicly by default.

## Testing policy

- Prefer meaningful tests over high test coverage.
- Test observable behavior rather than implementation details.
- Prioritize business logic, database operations, API endpoints, security and critical user workflows.
- Prefer integration tests where practical.
- Add regression tests when fixing bugs.
- Avoid excessive mocking and redundant tests.
- Do not create tests for trivial functions or purely cosmetic UI changes.
- Keep the test suite fast, simple and maintainable.
- Run relevant existing tests after modifying functionality.
- Do not modify tests merely to make an incorrect implementation pass.
- Do not pursue arbitrary code coverage targets.

## Docker development

- Use `compose.dev.yaml` with the untracked `.env.dev` for the development app
  and its separate MariaDB instance. Never point it at production analysis data.
- Start or rebuild the stack when needed with
  `docker compose --env-file .env.dev -f compose.dev.yaml up -d --build --wait`.
  Changes in mounted Python packages reload automatically; do not rebuild or
  restart production for ordinary development. Restart `analysis-dev` after
  migration changes and rebuild after dependency or unmounted-file changes.
- Keep the development port restricted to trusted clients. Never delete its
  database volume without explicit permission.

## Production deployment

Only deploy the production analysis service when explicitly requested. Images
are built and published to GHCR by the release workflow; never build a
production image locally. When requested, run the following steps sequentially
after the relevant tests, from the Grimmory Compose stack directory specified in
local machine instructions. If the directory is unknown, ask rather than
guessing.

### 1. Back up and select the release

Back up the analysis schema as described in `DESIGN.md`. Set
`ANALYSIS_IMAGE_TAG` in the stack's `.env` to the published release to deploy,
for example `ANALYSIS_IMAGE_TAG=0.2.0`. Pin an exact version; never use `latest`.

### 2. Pull and deploy

```sh
docker compose -f compose.yaml pull analysis
docker compose -f compose.yaml up -d --no-deps --no-build --wait --wait-timeout 120 analysis
```

### Rollback

Set `ANALYSIS_IMAGE_TAG` to the previous release and repeat the pull and deploy
commands. If the failed release already applied migrations, restore the database
backup instead; the old image may not work with the migrated schema.

### Rules

- Execute the steps sequentially and stop if any step fails.
- Only deploy the analysis service.
- Investigate container logs if deployment fails.
- Do not delete published release images.
- When production deployment is requested, consider the task complete only
  after successful deployment.
