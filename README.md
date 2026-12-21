# StockTicker-Pi

Raspberry Pi stock-ticker kiosk: FastAPI backend plus a no-build vanilla JS frontend.

Design: `docs/superpowers/specs/2026-12-21-stockticker-design.md`.

## Development

    uv venv --python 3.11 backend/.venv
    uv pip install --python backend/.venv -e "backend[dev]"
    cd backend && .venv/Scripts/python -m pytest -q   # Windows; .venv/bin/python on Linux
    node --test frontend/tests
