"""Voice-edit commands (Phase 3B): classify a spoken instruction and apply it to
selected text via the local LLM. Pure/headless -- no Windows, hotkey or audio imports;
see `vaani/desktop/` (3C/3D) for selection capture and app integration.
"""
from __future__ import annotations

from vaani.commands.interpret import Command, CommandKind, interpret
from vaani.commands.transform import CommandTransformer, TransformResult

__all__ = [
    "Command",
    "CommandKind",
    "interpret",
    "CommandTransformer",
    "TransformResult",
]
