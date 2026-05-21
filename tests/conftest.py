import os
import tempfile
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    tmp_dir = tempfile.mkdtemp()
    db_path = os.path.join(tmp_dir, "test_eventledger.sqlite")
    os.environ["EVENTLEDGER_DB_PATH"] = db_path

    import importlib
    from app import database, models, routes, main

    importlib.reload(database)
    importlib.reload(models)
    importlib.reload(routes)
    importlib.reload(main)

    with TestClient(main.app) as test_client:
        yield test_client

    if os.path.exists(db_path):
        os.remove(db_path)
