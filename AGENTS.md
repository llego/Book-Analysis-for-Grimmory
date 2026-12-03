# AGENTS

## Workflow

- Before implementation work, read `README.md` and `DESIGN.md`.
- Use `nix develop` for the development environment and `uv` for Python
  dependencies. Run tests with `uv run pytest tests/ -v`.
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
