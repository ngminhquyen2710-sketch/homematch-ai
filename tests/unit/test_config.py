from src.core.config import Settings


def test_allowed_origins_expands_localhost_and_loopback():
    s = Settings(origin="http://localhost:3000")
    assert "http://localhost:3000" in s.allowed_origins
    assert "http://127.0.0.1:3000" in s.allowed_origins
    assert "http://other.example" not in s.allowed_origins


def test_allowed_origins_handles_comma_separated():
    s = Settings(origin="http://localhost:3000, https://staging.homematch.vn")
    assert "http://localhost:3000" in s.allowed_origins
    assert "http://127.0.0.1:3000" in s.allowed_origins
    assert "https://staging.homematch.vn" in s.allowed_origins
    assert "https://other.example" not in s.allowed_origins
