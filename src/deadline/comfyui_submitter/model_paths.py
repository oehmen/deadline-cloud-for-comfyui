# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""Attach models at stable source paths and map their folders through OpenJD."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .get_local_assets import model_name
from .submit import _dump_template, read_job_template, write_private_text

MODEL_ROOTS_ENV = "COMFYUI_MODEL_ROOTS"
_RESERVED_FOLDERS = {"base_path", "is_default", "custom_nodes"}


@dataclass
class ModelAttachments:
    filenames: dict[str, Path]
    values: dict[str, str]


def attach_model_paths(
    models: dict[str, Path], directories: dict[str, str], template: Path
) -> ModelAttachments | None:
    """Update a bundle's template to map original model folders instead of staging copies.

    Only environments advertising COMFYUI_MODEL_ROOTS support this contract. Old studio
    templates, renamed/symlinked files that don't match their logical names, and templates
    without room for the extra parameters retain the existing staging behavior.
    """
    if not models:
        return None
    document = read_job_template(template)
    environments = [
        environment
        for environment in document.get("jobEnvironments", [])
        if (environment.get("variables") or {}).get(MODEL_ROOTS_ENV) == "[]"
    ]
    if not environments:
        return None

    roots: dict[tuple[str, Path], None] = {}
    filenames: dict[str, Path] = {}
    for key, source in sorted(models.items()):
        folder = directories.get(key, "")
        name = PurePosixPath(model_name(key).replace("\\", "/"))
        if (
            not re.fullmatch(r"[A-Za-z0-9_]+", folder)
            or folder in _RESERVED_FOLDERS
            or name.is_absolute()
            or not name.parts
            or ".." in name.parts
        ):
            return None
        try:
            source = source.resolve(strict=True)
            if not source.is_file() or len(source.parents) < len(name.parts):
                return None
            root = source.parents[len(name.parts) - 1]
            # Preserve spelling as well as layout: a Windows submission can run on a
            # case-sensitive worker. Symlinks may also resolve to a different name.
            if root.joinpath(*name.parts).parts != source.parts:
                return None
        except (OSError, ValueError):
            return None
        roots[folder, root] = None
        filenames[key] = source

    definitions = document.setdefault("parameterDefinitions", [])
    limit = 200 if "FEATURE_BUNDLE_1" in document.get("extensions", []) else 50
    if len(definitions) + len(roots) > limit:
        return None
    names = {definition["name"] for definition in definitions}
    values: dict[str, str] = {}
    variables: dict[str, str] = {}
    folders: list[list[str]] = []
    for index, (folder, root) in enumerate(roots):
        parameter = f"ComfyModelRoot{index}"
        variable = f"COMFYUI_MODEL_ROOT_{index}"
        if parameter in names or any(
            variable in environment["variables"] for environment in environments
        ):
            return None
        values[parameter] = str(root)
        variables[variable] = "{{Param." + parameter + "}}"
        folders.append([folder, variable])

    for parameter in values:
        definitions.append(
            {
                "name": parameter,
                "type": "PATH",
                "objectType": "DIRECTORY",
                # Only selected files are attached, never the entire model folder.
                "dataFlow": "NONE",
                # The Deadline Cloud library requires a hidden parameter to have a default or a
                # value in parameter_values.yaml, and checks this before it applies the values
                # submitted with the job. The submitted value replaces this empty default.
                "default": "",
                "userInterface": {"control": "HIDDEN"},
            }
        )
    for environment in environments:
        environment["variables"].update(variables)
        environment["variables"][MODEL_ROOTS_ENV] = json.dumps(folders)
    text = (
        json.dumps(document, indent=2)
        if template.suffix.lower() == ".json"
        else _dump_template(document)
    )
    write_private_text(template, text)
    return ModelAttachments(filenames=filenames, values=values)
