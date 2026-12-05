"""Security-relevant configuration of the API and the repository."""
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.main import app

REPO = Path(__file__).resolve().parents[1]


def test_cors_allows_origins_without_credentials():
    client = TestClient(app)
    r = client.options("/health", headers={"Origin": "https://evil.example",
                                           "Access-Control-Request-Method": "GET"})
    assert r.headers.get("access-control-allow-origin") == "*"
    assert "access-control-allow-credentials" not in r.headers


def test_no_cesium_or_jwt_tokens_in_tracked_source():
    files = subprocess.run(["git", "ls-files", "frontend/src", "backend", "photogrammetry", "services"],
                           cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    offenders = [f for f in files if (REPO / f).is_file() and "eyJhbGciOi" in (REPO / f).read_text(errors="ignore")]
    assert offenders == []
