# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Silences the log records the repository root's __init__.py makes under pytest.

Any directory with an __init__.py is a package to pytest, and the repository root has one,
because it's ComfyUI's custom-node entry point. Collecting the root as a package imports it, and
its /deadline route registration and value nodes then fail (there's no ComfyUI in a test
process), logging "failed to register the /deadline routes" and "failed to load the value nodes"
into the captured logs of every failing test. Under ComfyUI itself the records are real, so
they're only dropped here, by name and message.
"""

from __future__ import annotations

import logging

_NOT_UNDER_COMFYUI = (
    "failed to register the /deadline routes",
    "failed to load the value nodes",
)


class _NotUnderComfyUI(logging.Filter):
    """Drops the root __init__.py's registration errors, which only pytest triggers."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not any(text in message for text in _NOT_UNDER_COMFYUI)


logging.getLogger("__init__").addFilter(_NotUnderComfyUI())
