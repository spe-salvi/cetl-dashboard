"""
Shared clients for external services.

Public API
----------
- ``CanvasClient`` — Canvas REST primitive with retry, pagination, and cache
- ``retryable`` — decorator for full-jitter exponential backoff on any async function

Import example::

    from elearning_shared.clients import CanvasClient, retryable
"""

from elearning_shared.clients.canvas_client import CanvasClient
from elearning_shared.clients.retry import retryable

__all__ = ["CanvasClient", "retryable"]
