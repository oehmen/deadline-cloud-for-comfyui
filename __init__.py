# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""ComfyUI custom-node entry point, which makes src/ importable and registers the value nodes."""

import logging
import os
import sys

logger = logging.getLogger(__name__)

WEB_DIRECTORY = "./src/deadline/comfyui_submitter/web"
NODE_CLASS_MAPPINGS: dict = {}
NODE_DISPLAY_NAME_MAPPINGS: dict = {}

try:
    import deadline.comfyui_submitter  # noqa: F401
except ImportError:
    sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

try:
    from deadline.comfyui_submitter import routes  # noqa: F401
except Exception:  # Never break ComfyUI startup.
    logger.exception("Deadline Cloud Submitter: failed to register the /deadline routes")

# The Int Values, Float Values, Text Values and Combine Values nodes, on ComfyUI's comfy_api.latest
# node API.
try:
    from deadline.comfyui_submitter.value_nodes import (
        NODE_CLASS_MAPPINGS as _VALUE_NODES,
    )
    from deadline.comfyui_submitter.value_nodes import (
        NODE_DISPLAY_NAME_MAPPINGS as _VALUE_NODE_NAMES,
    )
except Exception:  # Never break ComfyUI startup.
    logger.exception("Deadline Cloud Submitter: failed to load the value nodes")
else:
    NODE_CLASS_MAPPINGS.update(_VALUE_NODES)
    NODE_DISPLAY_NAME_MAPPINGS.update(_VALUE_NODE_NAMES)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
