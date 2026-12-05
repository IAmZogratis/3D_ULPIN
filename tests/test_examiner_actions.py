"""Examiner decisions go to the hash-chained audit log, not browser memory."""
import pytest
from fastapi.testclient import TestClient

import backend.api.main as api
from backend.core.registry import RegistryStore


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "_REGISTRY_STORE", RegistryStore(db_path=str(tmp_path / "reg.db")))
    return TestClient(api.app)


def test_record_and_list_actions(client):
    r = client.post("/api/examiner/actions", json={
        "building_id": "BLR-BLD-00001", "action": "ACCEPT", "examiner": "A. Rao",
        "finding_id": "BLR-BLD-00001:CHK_PARCEL_CONTAIN", "tier": "T2", "note": "Parcel confirmed on site"})
    assert r.status_code == 201
    body = r.json()
    assert body["action"] == "EXAMINER_ACCEPT" and body["actor"] == "A. Rao" and len(body["this_hash"]) == 64
    client.post("/api/examiner/actions", json={"building_id": "BLR-BLD-00001", "action": "REJECT",
                                               "examiner": "A. Rao"})
    listed = client.get("/api/examiner/actions", params={"building_id": "BLR-BLD-00001"}).json()
    assert [e["action"] for e in listed] == ["EXAMINER_REJECT", "EXAMINER_ACCEPT"]
    assert listed[1]["payload"] == {"note": "Parcel confirmed on site", "tier": "T2"}
    assert client.get("/audit/verify").json()["valid"]


def test_override_needs_justification(client):
    r = client.post("/api/examiner/actions", json={"building_id": "B", "action": "OVERRIDE",
                                                   "examiner": "A. Rao", "note": "ok"})
    assert r.status_code == 422
    r = client.post("/api/examiner/actions", json={"building_id": "B", "action": "OVERRIDE",
                                                   "examiner": "A. Rao",
                                                   "note": "Sanctioned plan amendment 2026/114 covers it"})
    assert r.status_code == 201


def test_rejects_unknown_actions_and_anonymous(client):
    assert client.post("/api/examiner/actions", json={"building_id": "B", "action": "DELETE",
                                                      "examiner": "A. Rao"}).status_code == 422
    assert client.post("/api/examiner/actions", json={"building_id": "B", "action": "ACCEPT",
                                                      "examiner": ""}).status_code == 422
