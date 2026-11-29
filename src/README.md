# `src/` — Smart Widget System Source Code

* **Phase 0 (`src/core/`, `src/main.py`, `src/pyproject.toml`)**: **COMPLETE & FROZEN** (17/17 tests passing).
* **Phase 1 (`src/widgets/w01..w09`)**: Ready for parallel Hydrogen workers (see [`docs/work-orders/EXECUTION_ROADMAP.md`](../docs/work-orders/EXECUTION_ROADMAP.md)).
* **Phase 2 (`src/ai_companion/`)**: Ready for Neon + 6 Hydrogen sub-workers (see [`docs/work-orders/NEON_AI_WIDGET_ORCHESTRATION.md`](../docs/work-orders/NEON_AI_WIDGET_ORCHESTRATION.md)).

## Running Core Tests
```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests/core -v
```
