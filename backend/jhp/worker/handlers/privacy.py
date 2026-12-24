"""The privacy tasks (export, delete_everything) are WP1's handlers; this module only exposes them to the registry."""
from __future__ import annotations

from jhp.export import handlers as export_handlers

HANDLERS = export_handlers.HANDLERS
