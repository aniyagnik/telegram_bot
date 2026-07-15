"""Shared pytest fixtures — each test gets a fresh in-memory-equivalent
SQLite DB (a temp file, since the oversell/concurrency tests need multiple
threads sharing one DB, which :memory: doesn't support across connections)."""
import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def isolated_db(monkeypatch):
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")

    # session.py reads DATABASE_URL at import time, so re-import fresh
    import importlib

    import src.db.session as session_module
    importlib.reload(session_module)

    # tools/*.py import `get_session`/`SessionLocal` by reference at import
    # time too, so reload every module that touches the DB, in dependency order.
    import src.db.seed as seed_module
    import src.tools.analytics as analytics_module
    import src.tools.billing as billing_module
    import src.tools.billing_finalize as finalize_module
    import src.tools.inventory as inventory_module
    import src.tools.khata as khata_module
    import src.tools.preferences as preferences_module

    for mod in (inventory_module, billing_module, finalize_module, khata_module,
                analytics_module, preferences_module, seed_module):
        importlib.reload(mod)

    session_module.init_db()
    seed_module.seed()

    yield {
        "billing": billing_module,
        "finalize": finalize_module,
        "inventory": inventory_module,
        "khata": khata_module,
    }

    os.remove(path)
    for ext in ("-wal", "-shm"):
        if os.path.exists(path + ext):
            os.remove(path + ext)
