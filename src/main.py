"""Root application entrypoint forwarding to src.api.main:app."""

from src.api.main import app

__all__ = ["app"]
