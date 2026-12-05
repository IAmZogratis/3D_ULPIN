"""The audit log is hash-chained; verification must catch edits and survive concurrency."""
import sqlite3
import threading

from backend.core.registry import RegistryStore


def _store(tmp_path):
    return RegistryStore(db_path=str(tmp_path / "registry.db"))


def test_empty_and_appended_chain_verifies(tmp_path):
    store = _store(tmp_path)
    assert store.verify_audit_chain() == {"valid": True, "entries": 0, "first_invalid_log_id": None,
                                          "head": store.verify_audit_chain()["head"]}
    for i in range(3):
        store.append_audit_log(rid=f"R{i}", action="VALIDATE_T0", actor="test", payload={"i": i},
                               finding_id=f"F{i}" if i % 2 else None)
    res = store.verify_audit_chain()
    assert res["valid"] and res["entries"] == 3


def test_tampering_is_detected(tmp_path):
    store = _store(tmp_path)
    for i in range(4):
        store.append_audit_log(rid="R", action="A", actor="test", payload={"i": i})
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE audit_log SET payload_json = ? WHERE log_id = 3", ('{"i": 99}',))
    res = store.verify_audit_chain()
    assert res == {"valid": False, "entries": 3, "first_invalid_log_id": 3, "reason": "hash mismatch"}


def test_deleted_row_breaks_the_link(tmp_path):
    store = _store(tmp_path)
    for i in range(3):
        store.append_audit_log(rid="R", action="A", actor="test", payload={"i": i})
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("DELETE FROM audit_log WHERE log_id = 2")
    res = store.verify_audit_chain()
    assert not res["valid"] and res["first_invalid_log_id"] == 3 and res["reason"] == "broken link"


def test_concurrent_writers_keep_a_single_chain(tmp_path):
    store = _store(tmp_path)
    errors = []

    def writer(n):
        try:
            for i in range(10):
                store.append_audit_log(rid=f"W{n}", action="A", actor="t", payload={"n": n, "i": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    res = store.verify_audit_chain()
    assert res["valid"] and res["entries"] == 40
