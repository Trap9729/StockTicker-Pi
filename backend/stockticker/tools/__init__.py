"""Analysis tool registry. Add future tools to TOOLS; the alert engine runs them all."""

from __future__ import annotations

from .base import AlertEvent, Tool
from .price_limit import PriceLimitTool

TOOLS: list[Tool] = [PriceLimitTool()]

__all__ = ["AlertEvent", "Tool", "TOOLS", "PriceLimitTool"]
