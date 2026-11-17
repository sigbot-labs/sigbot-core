"""Synthetic truthsocial HTTP/WebSocket/MCP/A2A boundary."""

from .service import SocialServiceFactory

app = SocialServiceFactory.create("truthsocial")
