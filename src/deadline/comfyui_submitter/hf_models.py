# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Finds the local models that are public on Hugging Face, so the job downloads them on the worker
instead of uploading them with job attachments.

A model qualifies when its workflow node names a ``https://huggingface.co/<owner>/<repo>/resolve/
<revision>/<path>`` URL and the file on Hugging Face matches the local file. A ``HEAD`` request
returns the file's size, its SHA-256 and the commit of the revision without downloading it. The
job pins that commit, so a later change to ``main`` doesn't change the job's models.

The matching mode decides how a local file is compared with the file on Hugging Face:

- ``off``: every model is attached, as before. This is the default.
- ``size``: the sizes are equal.
- ``sha256``: the sizes and SHA-256 are equal. This reads the whole local file, once: the result is
  cached by path, size and modification time.

The submitter only reads the token (``HF_TOKEN``) to ``HEAD`` gated repos. It never puts it in the
job.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

HF_HOST = "huggingface.co"
MATCH_ENV_VAR = "COMFYUI_DEADLINE_HF_MATCH"
MATCH_CONFIG_KEY = "huggingface_match"
MATCH_MODES = ("off", "size", "sha256")
DEFAULT_MATCH_MODE = "off"
GATED_ENV_VAR = "COMFYUI_DEADLINE_HF_GATED"

# The job environment that downloads the models, and its embedded file that holds the list.
ENVIRONMENT_NAME = "HuggingFaceModels"
LIST_FILE_NAME = "Downloads"
# The server environment adds the model paths file that this variable names.
HOOK_VARIABLE = "COMFYUI_HF_MODEL_PATHS"
WORKER_SCRIPT = Path(__file__).with_name("hf_download.py")
# OpenJD limits an embedded file's data to 64 KiB. Leave room for the rest of the template.
MAX_LIST_CHARS = 60_000

_OWNER_OR_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
_REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}|refs/pr/[0-9]{1,9}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_FOLDER = re.compile(r"[A-Za-z0-9_]+")
# ComfyUI reads these keys of an extra model paths file as settings, or as code to load.
_RESERVED_FOLDERS = frozenset({"base_path", "is_default", "custom_nodes"})
_HASH_CHUNK = 8 * 1024 * 1024
# The most renames of a repo that a request follows.
_MAX_MOVES = 3


@dataclass(frozen=True)
class HFRef:
    """Where a file is on Hugging Face: a model repo, a revision and a path in the repo."""

    repo: str
    revision: str
    path: str


@dataclass(frozen=True)
class HFRemote:
    """What Hugging Face says about a file. sha256 is None for a file that isn't in LFS."""

    size: int
    sha256: str | None
    commit: str
    # Where the file is now, when the repo was renamed or moved and Hugging Face redirected to it.
    moved_to: HFRef | None = None


def match_mode(config: Mapping[str, Any] | None = None) -> str:
    """The matching mode: the environment variable, then the config file, then the default."""
    value = os.environ.get(MATCH_ENV_VAR) or (config or {}).get(MATCH_CONFIG_KEY)
    if not value:
        return DEFAULT_MATCH_MODE
    value = str(value).strip().lower()
    if value not in MATCH_MODES:
        logger.warning(
            "Ignoring the Hugging Face matching mode %r. Use one of %s.", value, MATCH_MODES
        )
        return DEFAULT_MATCH_MODE
    return value


def parse_hf_url(url: Any) -> HFRef | None:
    """
    The Hugging Face model file that a URL names, or None if it isn't a
    ``https://huggingface.co/<owner>/<repo>/resolve/<revision>/<path>`` URL. Only that exact form
    qualifies: another host, a dataset or space URL, a link to a page and a URL with a login or a
    port are not downloaded on the worker.
    """
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        parts = urllib.parse.urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme != "https"
        or (parts.hostname or "").lower() != HF_HOST
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or parts.fragment
    ):
        return None
    segments = parts.path.split("/")
    # ['', owner, repo, 'resolve', revision, path...]
    if len(segments) < 6 or segments[0] != "" or segments[3] != "resolve":
        return None
    owner, repo = segments[1], segments[2]
    revision = urllib.parse.unquote(segments[4])
    path_parts = [urllib.parse.unquote(part) for part in segments[5:]]
    if not (_OWNER_OR_REPO.fullmatch(owner) and _OWNER_OR_REPO.fullmatch(repo)):
        return None
    if not _REVISION.fullmatch(revision):
        return None
    if any(part in ("", ".", "..") or "\\" in part or "\x00" in part for part in path_parts):
        return None
    return HFRef(f"{owner}/{repo}", revision, "/".join(path_parts))


def resolve_url(ref: HFRef, revision: str | None = None) -> str:
    """The URL of the file, at its own revision or at a given one."""
    quoted_path = "/".join(urllib.parse.quote(part, safe="") for part in ref.path.split("/"))
    quoted_revision = urllib.parse.quote(revision or ref.revision, safe="")
    return f"https://{HF_HOST}/{ref.repo}/resolve/{quoted_revision}/{quoted_path}"


def hf_token() -> str | None:
    """
    The token for the ``HEAD`` request of a gated or private repo, from the workstation:
    ``HF_TOKEN`` or ``HUGGING_FACE_HUB_TOKEN``, or the file ``hf auth login`` writes. It's only
    sent to huggingface.co, and never put in the job.
    """
    for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    home = os.environ.get("HF_HOME") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"),
        "huggingface",
    )
    try:
        return Path(home, "token").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hugging Face answers a request for an LFS file with the file's headers and a redirect."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def head_remote(
    ref: HFRef, token: str | None = None, timeout: float = 20.0, opener: Any = None
) -> HFRemote | None:
    """
    Sends a ``HEAD`` request for the file and reads its size, SHA-256 and the commit of the revision.
    A redirect to another file on huggingface.co, which is how Hugging Face answers for a repo
    that was renamed, is followed, and the new location is in ``moved_to``. Returns None when the
    file isn't reachable, such as a gated repo without a token, or doesn't report a size and a
    commit.
    """
    headers = {"User-Agent": "deadline-cloud-for-comfyui"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    current = ref
    for _ in range(_MAX_MOVES + 1):
        request = urllib.request.Request(resolve_url(current), headers=headers, method="HEAD")
        try:
            response = (opener or _OPENER).open(request, timeout=timeout)
            response_headers = response.headers
            response.close()
        except urllib.error.HTTPError as e:
            # The redirect to the CDN carries the headers, so it's the answer, not an error.
            if not 300 <= e.code < 400:
                logger.info("Hugging Face answered %s for %s/%s", e.code, ref.repo, ref.path)
                return None
            response_headers = e.headers
        except (urllib.error.URLError, OSError, ValueError) as e:
            logger.info("Couldn't reach Hugging Face for %s/%s: %s", ref.repo, ref.path, e)
            return None
        found = _remote_from_headers(response_headers)
        if found is not None:
            return replace(found, moved_to=current if current != ref else None)
        # Without the file's headers, a redirect to another file on huggingface.co is a move.
        location = response_headers.get("Location")
        moved = None
        if location:
            moved = parse_hf_url(urllib.parse.urljoin(resolve_url(current), location))
        if moved is None:
            return None
        current = replace(moved, revision=ref.revision)
    return None


def _remote_from_headers(headers: Any) -> HFRemote | None:
    commit = (headers.get("X-Repo-Commit") or "").strip().lower()
    size_text = headers.get("X-Linked-Size") or headers.get("Content-Length") or ""
    if not _COMMIT.fullmatch(commit) or not size_text.strip().isdigit():
        return None
    # An LFS file's ETag is its SHA-256. A regular file's is a git hash, which isn't comparable.
    etag = (headers.get("X-Linked-Etag") or "").strip().strip('"').lower()
    if etag.startswith("w/"):
        etag = etag[2:].strip('"')
    return HFRemote(int(size_text), etag if _SHA256.fullmatch(etag) else None, commit)


# The panel asks for its plan each time the workflow or a setting changes. Each model would cost a
# HEAD request every time. Briefly cache failures too, but submit with a fresh check.
_HEAD_TTL_SECONDS = 300.0
_FAILURE_TTL_SECONDS = 30.0
_head_answers: dict[tuple[HFRef, bool], tuple[float, HFRemote | None]] = {}


def cached_head(ref: HFRef, token: str | None = None) -> HFRemote | None:
    """Limit the wait for panel previews without storing credentials."""
    key = (ref, bool(token))
    kept = _head_answers.get(key)
    if kept is not None and time.monotonic() < kept[0]:
        return kept[1]
    answer = head_remote(ref, token, timeout=3.0)
    ttl = _HEAD_TTL_SECONDS if answer is not None else _FAILURE_TTL_SECONDS
    _head_answers[key] = (time.monotonic() + ttl, answer)
    return answer


def clear_head_cache() -> None:
    _head_answers.clear()


class HashCache:
    """
    SHA-256 of local files, by path, size and modification time. The file is optional: without it,
    the hashes only last as long as the object.
    """

    def __init__(self, path: Path | None = None):
        self.path = path
        self._entries: dict[str, dict[str, Any]] = {}
        self._dirty = False
        if path is not None:
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._entries = {k: v for k, v in loaded.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                pass

    def sha256(self, file: Path) -> str:
        stat = file.stat()
        key = str(file)
        cached = self._entries.get(key)
        if (
            cached
            and cached.get("size") == stat.st_size
            and cached.get("mtime_ns") == stat.st_mtime_ns
            and isinstance(cached.get("sha256"), str)
        ):
            return cached["sha256"]
        digest = hashlib.sha256()
        with open(file, "rb") as f:
            while chunk := f.read(_HASH_CHUNK):
                digest.update(chunk)
        self._entries[key] = {
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "sha256": digest.hexdigest(),
        }
        self._dirty = True
        return digest.hexdigest()

    def save(self) -> None:
        if self.path is None or not self._dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._entries), encoding="utf-8")
            self._dirty = False
        except OSError:
            logger.warning("Couldn't save the SHA-256 cache %s", self.path)


def matches(local: Path, remote: HFRemote, mode: str, cache: HashCache | None = None) -> bool:
    """
    Whether the local file is the file on Hugging Face, in the given mode. A file that Hugging Face
    reports no SHA-256 for can't match in sha256 mode, since there is nothing to compare.
    """
    if mode not in ("size", "sha256"):
        return False
    try:
        if local.stat().st_size != remote.size:
            return False
        if mode == "size":
            return True
        if remote.sha256 is None:
            return False
        return (cache or HashCache()).sha256(local) == remote.sha256
    except OSError:
        return False


def valid_target(directory: str, name: str) -> bool:
    """
    Whether a model can be placed at <directory>/<name> in an extra model paths file: the folder
    is a plain ComfyUI folder name and the name has no way out of it.
    """
    if not _FOLDER.fullmatch(directory) or directory in _RESERVED_FOLDERS:
        return False
    parts = name.replace("\\", "/").split("/")
    return bool(name) and all(part not in ("", ".", "..") and "\x00" not in part for part in parts)


def entry_for(directory: str, name: str, ref: HFRef, remote: HFRemote) -> dict[str, Any]:
    """One item of the download list. The revision is the commit, never a branch name."""
    where = remote.moved_to or ref
    return {
        "directory": directory,
        "name": name.replace("\\", "/"),
        "repo": where.repo,
        "path": where.path,
        "revision": remote.commit,
        "size": remote.size,
        "sha256": remote.sha256 or "",
    }


def plan_downloads(
    models: Mapping[str, Path],
    directories: Mapping[str, str],
    urls: Mapping[str, str],
    mode: str,
    *,
    token: str | None = None,
    cache: HashCache | None = None,
    head: Callable[[HFRef, str | None], HFRemote | None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """
    Decides which local models the worker downloads from Hugging Face.

    models, directories and urls are by model ID (``<folder>/<name>``): the local file, the folder
    type and the URL on the model's node. Returns the download list, sorted, and the reason why a
    model with a Hugging Face URL isn't in it, by model ID, so that the panel can say so. A model
    without a Hugging Face URL isn't mentioned: it's attached as before.
    """
    if mode not in ("size", "sha256"):
        return [], {}
    probe = head or (lambda ref, tok: head_remote(ref, tok))
    entries: dict[str, dict[str, Any]] = {}
    skipped: dict[str, str] = {}
    for key, local in sorted(models.items()):
        ref = parse_hf_url(urls.get(key))
        if ref is None:
            continue
        directory = directories.get(key, "")
        name = key.split("/", 1)[-1]
        if not valid_target(directory, name):
            skipped[key] = "its folder or name can't be set up on the worker"
            continue
        remote = probe(ref, None)
        if remote is None and token:
            remote = probe(ref, token)
        if remote is None:
            skipped[key] = "Hugging Face doesn't report its size, for example a gated repo"
        elif not matches(local, remote, mode, cache):
            skipped[key] = f"the local file differs from the one on Hugging Face ({mode} check)"
        else:
            entries[key] = entry_for(directory, name, ref, remote)
    if cache is not None:
        cache.save()
    return [entries[key] for key in sorted(entries)], skipped


def model_urls(ui_nodes: Any) -> dict[str, str]:
    """
    The download URL of each model that UI-format nodes declare, by model ID. ``ui_nodes`` is what
    ``_workflow_nodes`` yields: every node of the workflow, including those in subgraphs. A model
    that two nodes declare with different URLs isn't listed, since the workflow doesn't say which
    is the right one.
    """
    found: dict[str, str] = {}
    conflicts: set[str] = set()
    for node in ui_nodes:
        properties = node.get("properties") if isinstance(node, Mapping) else None
        models = properties.get("models") if isinstance(properties, Mapping) else None
        if not isinstance(models, list):
            continue
        for model in models:
            if not isinstance(model, Mapping):
                continue
            directory, name, url = model.get("directory"), model.get("name"), model.get("url")
            if not (isinstance(directory, str) and isinstance(name, str) and isinstance(url, str)):
                continue
            key = f"{directory}/{name.replace(chr(92), '/')}"
            if key in found and found[key] != url:
                conflicts.add(key)
            found[key] = url
    return {key: url for key, url in found.items() if key not in conflicts}


def supports_downloads(document: Mapping[str, Any]) -> bool:
    """
    Whether the job template's ComfyUI server environment adds the model paths file that the
    download environment writes. A studio's own template without that hook would never load the
    downloaded models, so its models are attached instead.
    """
    for environment in document.get("jobEnvironments") or []:
        files = ((environment or {}).get("script") or {}).get("embeddedFiles") or []
        if any(HOOK_VARIABLE in str(f.get("data", "")) for f in files if isinstance(f, dict)):
            return True
    return False


def download_environment(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """
    The job environment that downloads the list's models before ComfyUI starts. Its script is
    hf_download.py, embedded as it is. The secret's name isn't set here, so that a queue
    environment can set COMFYUI_HF_SECRET_NAME for its own queue.
    """
    return {
        "name": ENVIRONMENT_NAME,
        "description": (
            "Downloads the models in the Downloads list from Hugging Face to the fleet's "
            "persistent volume, and reuses the files that are already there. The token for gated "
            "repos is read from AWS Secrets Manager with the queue role, inside the download "
            "process only."
        ),
        "variables": {"COMFYUI_SESSION_DIR": "{{Session.WorkingDirectory}}"},
        "script": {
            "actions": {
                "onEnter": {
                    "command": "python",
                    "args": ["{{Env.File.Download}}", "{{Env.File.Downloads}}"],
                    "timeout": 7200,
                }
            },
            "embeddedFiles": [
                {
                    "name": LIST_FILE_NAME,
                    "filename": "huggingface-models.json",
                    "type": "TEXT",
                    "data": json.dumps(entries, indent=1, sort_keys=True),
                },
                {
                    "name": "Download",
                    "filename": "download-huggingface-models.py",
                    "type": "TEXT",
                    "data": WORKER_SCRIPT.read_text(encoding="utf-8").replace("\r\n", "\n"),
                },
            ],
        },
    }


def apply_download_list(document: dict[str, Any], entries: list[dict[str, Any]]) -> bool:
    """
    Adds the download environment, first, to the job template, in place. Returns False, and leaves
    the template as it was, when the template can't load the downloaded models or the list is too
    long to embed, so that the caller attaches the models instead.
    """
    if not entries or not supports_downloads(document):
        return False
    environment = download_environment(entries)
    if len(environment["script"]["embeddedFiles"][0]["data"]) > MAX_LIST_CHARS:
        return False
    environments = [
        e for e in document.get("jobEnvironments") or [] if e.get("name") != ENVIRONMENT_NAME
    ]
    document["jobEnvironments"] = [environment, *environments]
    return True
