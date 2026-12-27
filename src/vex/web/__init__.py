"""T02 web dashboard: a browser client surface over the T01 hosted API."""

from .server import WebApp, WebError, make_handler, serve

__all__ = ["WebApp", "WebError", "make_handler", "serve"]