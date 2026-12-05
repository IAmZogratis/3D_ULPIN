"""NodeODM client against a fake HTTP session (no network)."""
import io
import json
import zipfile

import pytest

from photogrammetry.ingestion.odm_client import ODMClient, ODMError, TaskStatus


class FakeResp:
    def __init__(self, data=None, status=200, content=b"", ctype="application/json"):
        self._data, self.status_code, self._content = data, status, content
        self.headers = {"content-type": ctype}
        self.text = json.dumps(data) if data is not None else ""

    def json(self):
        if self._data is None:
            raise ValueError
        return self._data

    def iter_content(self, chunk_size=1):
        yield self._content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def _hit(self, method, url, **kw):
        path = url.split("://", 1)[1].split("/", 1)[1]
        self.calls.append((method, "/" + path, kw))
        handler = self.routes[(method, "/" + path)]
        return handler(**kw) if callable(handler) else handler

    def get(self, url, **kw):
        return self._hit("GET", url, **kw)

    def post(self, url, **kw):
        return self._hit("POST", url, **kw)


def _images(tmp_path, n=3):
    files = []
    for i in range(n):
        f = tmp_path / f"IMG_{i}.JPG"
        f.write_bytes(b"\xff\xd8fake")
        files.append(f)
    return files


def test_create_task_uploads_in_batches_and_commits(tmp_path):
    uploads = []
    session = FakeSession({
        ("POST", "/task/new/init"): FakeResp({"uuid": "abc"}),
        ("POST", "/task/new/upload/abc"): lambda files, **_: (uploads.append(len(files)), FakeResp({"success": True}))[1],
        ("POST", "/task/new/commit/abc"): FakeResp({"uuid": "abc"}),
    })
    client = ODMClient("http://odm:3000", token="t", session=session)
    uuid = client.create_task(_images(tmp_path, 5), name="s", batch_size=2)
    assert uuid == "abc"
    assert uploads == [2, 2, 1]
    init_kw = session.calls[0][2]
    assert init_kw["params"] == {"token": "t"}
    # NodeODM only parses multipart/form-data here; a urlencoded body is ignored.
    assert "data" not in init_kw
    assert init_kw["files"]["name"] == (None, "s")
    opts = {o["name"]: o["value"] for o in json.loads(init_kw["files"]["options"][1])}
    assert opts["dsm"] is True and opts["dtm"] is True


def test_create_task_needs_two_images(tmp_path):
    client = ODMClient(session=FakeSession({}))
    with pytest.raises(ODMError, match="at least 2"):
        client.create_task(_images(tmp_path, 1))


def test_wait_raises_with_log_tail_on_failure():
    session = FakeSession({
        ("GET", "/task/x/info"): FakeResp({"status": {"code": TaskStatus.FAILED, "errorMessage": "boom"},
                                           "progress": 40}),
        ("GET", "/task/x/output"): FakeResp(["line1", "Not enough features"]),
    })
    with pytest.raises(ODMError, match="Not enough features"):
        ODMClient(session=session).wait_for_completion("x", poll_s=0)


def test_download_products_unpacks_archive(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel in ("odm_dem/dsm.tif", "odm_dem/dtm.tif", "odm_orthophoto/odm_orthophoto.tif"):
            zf.writestr(rel, b"x")
    session = FakeSession({("GET", "/task/u/download/all.zip"):
                           FakeResp(content=buf.getvalue(), ctype="application/zip")})
    products = ODMClient(session=session).download_products("u", tmp_path)
    assert set(products) == {"dsm", "dtm", "orthophoto"}
    assert not (tmp_path / "all.zip").exists()


def test_download_products_rejects_path_traversal(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", b"x")
    session = FakeSession({("GET", "/task/u/download/all.zip"):
                           FakeResp(content=buf.getvalue(), ctype="application/zip")})
    with pytest.raises(ODMError, match="outside"):
        ODMClient(session=session).download_products("u", tmp_path / "out")


def test_missing_asset_reported():
    session = FakeSession({("GET", "/task/u/download/all.zip"): FakeResp({"error": "Asset not ready"})})
    with pytest.raises(ODMError, match="not ready"):
        ODMClient(session=session).download_asset("u", "all.zip", "/tmp/unused-odm-test")


def test_health_offline():
    def boom(**_):
        raise ConnectionError("refused")
    assert ODMClient(session=FakeSession({("GET", "/info"): boom})).check_health()["online"] is False


def test_default_session_retries_gets_but_not_posts():
    adapter = ODMClient().http.get_adapter("http://odm:3000/info")
    retry = adapter.max_retries
    assert retry.total == 3 and retry.read == 3
    assert "GET" in retry.allowed_methods and "POST" not in retry.allowed_methods
