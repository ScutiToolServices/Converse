"""scuti_converse service module for the Converse voice agent.
The service adds HTTP, WebSocket, MCP, settings and storage to the scuti_converse package.
"""
from .app import build_app
from .config import load_settings
from .options import make_config, live
from .sockets import _SessionManager

__all__ = ["build_app", "load_settings", "make_config", "live", "_SessionManager"]
