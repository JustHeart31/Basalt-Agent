# Repository Guidelines for AI & Human Collaborators

This repository is built iteratively: the user describes an idea or agent mechanism, and we design, implement, test, and document it cleanly.

## Engineering Standards

1. **Keep modules decoupled**: Separate contracts/types, model adapters, tools, execution environments, memory, and agent control loops.
2. **Strict typing**: All new code in `src/` and `tests/` must pass `mypy src tests` (`strict = true`).
3. **Offline tests for every mechanism**: Use deterministic fakes/stubs in `tests/unit/` so core loop behavior, error handling, and edge cases are verified without network calls. Mark real-API tests with `@pytest.mark.integration`.
4. **Record design shifts**: When introducing a new mechanism or changing a core contract, add or update an ADR in `docs/decisions/` and keep `docs/ARCHITECTURE.md` accurate.
5. **Run the full quality gate before finishing**:
   ```bash
   ./scripts/check.sh
   ```
   (or `make check`).
6. **Secret hygiene**: Never commit `.env`, API keys, or runtime trajectory logs.
