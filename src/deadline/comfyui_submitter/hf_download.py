# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
Downloads the models in the job's Hugging Face list to the fleet's persistent volume.

This file runs on the worker, as the HuggingFaceModels job environment's onEnter action, with the
conda environment's Python. The submitter embeds it in the job template: it can't import anything
from this package. It only uses the standard library. It reads the token with boto3 if the
environment has it, and with the aws CLI of the worker image if not.

    python download-huggingface-models.py <list.json>

The token is read from AWS Secrets Manager with the queue role and stays in this process: it isn't
exported with openjd_env, put in a job parameter, passed on a command line or logged.
"""

import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOST = "huggingface.co"
DEFAULT_SECRET = "deadline-cloud/comfyui/huggingface"
CHUNK = 8 * 1024 * 1024
# Free space to leave on the volume after a download.
MARGIN = 1024**3
OWNER_OR_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}|refs/pr/[0-9]{1,9}")
SHA256 = re.compile(r"[0-9a-f]{64}")
FOLDER = re.compile(r"[A-Za-z0-9_]+")
RESERVED = {"base_path", "is_default", "custom_nodes"}
TOKEN_CHARS = re.compile(r"[A-Za-z0-9_.~+/=-]{8,512}")
# Every secret value this process read, so that no message can show one.
SECRETS: list[str] = []


class Fail(Exception):
    pass


def redact(text):
    for secret in SECRETS:
        text = text.replace(secret, "***")
    return text


def log(message):
    # Every line starts with "hf: ", so a model name can't write an OpenJD control line.
    text = redact(str(message)).replace("\r", " ").replace("\n", " | ")
    # One write, so lines from the download threads don't mix.
    sys.stdout.write("hf: " + text + "\n")
    sys.stdout.flush()


def safe_parts(value):
    parts = value.replace("\\", "/").split("/")
    return all(part not in ("", ".", "..") and "\0" not in part for part in parts)


def check_entry(entry):
    """The list is part of the job, so every field is checked before it builds a path or a URL."""
    try:
        owner, name = entry["repo"].split("/")
        ok = (
            OWNER_OR_REPO.fullmatch(owner)
            and OWNER_OR_REPO.fullmatch(name)
            and REVISION.fullmatch(entry["revision"])
            and safe_parts(entry["path"])
            and safe_parts(entry["name"])
            and FOLDER.fullmatch(entry["directory"])
            and entry["directory"] not in RESERVED
            and isinstance(entry["size"], int)
            and entry["size"] >= 0
            and (entry["sha256"] == "" or SHA256.fullmatch(entry["sha256"]))
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise Fail("The download list has an entry that isn't valid: " + repr(entry)[:200])


def secret_text(name, region):
    """
    The secret's value, or None. The queue role's credentials come from the session's AWS_PROFILE.
    The conda environment of the comfy package has no boto3, so the aws CLI of the worker image
    reads it when boto3 isn't there. The value only goes through a pipe into this process.
    """
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        pass
    else:
        try:
            client = boto3.client("secretsmanager", region_name=region)
            return client.get_secret_value(SecretId=name)["SecretString"]
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "unknown")
        except BotoCoreError as e:
            code = type(e).__name__
        log(f"Couldn't read the secret {name} ({code}). Models download without a token")
        return None
    aws = shutil.which("aws")
    if aws is None:
        log("Neither boto3 nor the aws CLI is installed, so models download without a token")
        return None
    command = [aws, "secretsmanager", "get-secret-value", "--secret-id", name]
    command += ["--query", "SecretString", "--output", "text"]
    if region:
        command += ["--region", region]
    try:
        result = subprocess.run(
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as e:
        log(f"Couldn't run the aws CLI ({type(e).__name__}). Models download without a token")
        return None
    if result.returncode != 0:
        # The error's own code, such as ResourceNotFoundException. Nothing else from the CLI.
        found = re.search(r"\((\w+)\)", result.stderr)
        code = found.group(1) if found else f"exit {result.returncode}"
        log(f"Couldn't read the secret {name} ({code}). Models download without a token")
        return None
    return result.stdout.rstrip("\n")


def read_token():
    """The token from Secrets Manager with the queue role, or None. It stays in this process."""
    name = os.environ.get("COMFYUI_HF_SECRET_NAME", DEFAULT_SECRET)
    if not name:
        log("COMFYUI_HF_SECRET_NAME is empty, so models download without a token")
        return None
    region = os.environ.get("COMFYUI_HF_SECRET_REGION") or None
    # A secret's ARN names its region, which a request to another region doesn't find.
    arn = re.match(r"arn:aws[a-z-]*:secretsmanager:([a-z0-9-]+):", name)
    if arn:
        region = arn.group(1)
    text = secret_text(name, region)
    if text is None:
        return None
    token = None
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            token = value.get("HF_TOKEN") or value.get("token")
        elif isinstance(value, str):
            token = value
    except ValueError:
        token = text
    token = token.strip() if isinstance(token, str) else ""
    if not TOKEN_CHARS.fullmatch(token):
        log(f"The secret {name} holds no usable HF_TOKEN. Models download without a token")
        return None
    SECRETS.append(token)
    log(f"Read the Hugging Face token from the secret {name}")
    return token


def cache_root(session):
    """
    Deadline Cloud sets DEADLINE_PERSISTENT_MOUNT to the persistent volume's mount path when the
    fleet has one. Without it, the files go in the session and the next job downloads them again.
    """
    configured = os.environ.get("COMFYUI_HF_CACHE_DIR")
    if configured:
        return Path(configured)
    mount = os.environ.get("DEADLINE_PERSISTENT_MOUNT")
    if mount and Path(mount).is_dir() and os.access(mount, os.W_OK | os.X_OK):
        return Path(mount) / "hf-models"
    log(
        "The fleet has no writable persistent volume, so models download to the session and aren't reused"
    )
    return session / "hf-models"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def open_stream(url, token):
    """GET with the redirects followed here, so that the token only goes to huggingface.co."""
    for _ in range(6):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https":
            raise Fail("Hugging Face redirected to a URL that isn't https")
        headers = {"User-Agent": "deadline-cloud-for-comfyui"}
        if token and (parts.hostname or "").lower() == HOST:
            headers["Authorization"] = "Bearer " + token
        try:
            return OPENER.open(urllib.request.Request(url, headers=headers), timeout=60)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = urllib.parse.urljoin(url, e.headers["Location"])
                continue
            if e.code in (401, 403):
                hint = (
                    "" if token else " This needs a token: store it in the Secrets Manager secret"
                )
                raise Fail(f"Hugging Face refused the download (HTTP {e.code}).{hint}")
            raise Fail(f"Hugging Face answered HTTP {e.code}")
    raise Fail("Hugging Face redirected too many times")


def lock_exclusively(file):
    """Waits for the lock on the file. The worker is Linux, where this always locks."""
    if sys.platform != "win32":
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX)


def revision_path(entry, root):
    return root.joinpath(*entry["repo"].split("/"), entry["revision"], *entry["path"].split("/"))


def cache_path(entry, root):
    if entry["sha256"]:
        return root / ".sha256" / entry["sha256"]
    return revision_path(entry, root)


def fingerprint(path):
    stat = path.stat()
    return f"{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"


def reusable(path, entry):
    """Trust a verified, unchanged blob, or verify unmarked content before reuse."""
    if not path.is_file() or path.stat().st_size != entry["size"]:
        return False
    if not entry["sha256"]:
        return True
    stamp = path.with_suffix(".verified")
    identity = fingerprint(path)
    try:
        if stamp.read_bytes() == identity.encode():
            return True
    except FileNotFoundError:
        pass
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != entry["sha256"] or identity != fingerprint(path):
        return False
    stamp.write_text(identity, encoding="ascii")
    return True


def check_space(entries, root):
    """Budget once for distinct missing files before parallel transfers start."""
    missing = {}
    for entry in entries:
        dest = cache_path(entry, root)
        if dest not in missing and not reusable(dest, entry):
            missing[dest] = entry["size"]
    required = sum(missing.values())
    if missing and shutil.disk_usage(root).free < required + MARGIN:
        raise Fail(f"Not enough free space in {root} for {required} bytes plus a 1 GiB reserve")


def fetch(entry, root, token):
    """Keep a hard link for each revision while sharing the verified bytes."""
    dest = cache_path(entry, root)
    path, seconds, downloaded = fetch_blob(entry, root, token, dest)
    revision = revision_path(entry, root)
    if revision != path:
        revision.parent.mkdir(parents=True, exist_ok=True)
        if not revision.exists() or not revision.samefile(path):
            temporary = revision.with_name(revision.name + ".link-" + os.urandom(8).hex())
            try:
                os.link(path, temporary)
                os.replace(temporary, revision)
            finally:
                temporary.unlink(missing_ok=True)
    return revision, seconds, downloaded


def fetch_blob(entry, root, token, dest):
    """Serialize transfers of the same digest across sessions on a worker."""
    size = entry["size"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # Another session on the same volume downloads the file once. The others wait, then reuse it.
    with open(dest.with_name(dest.name + ".lock"), "w") as lock:
        lock_exclusively(lock)
        if reusable(dest, entry):
            log(f"Reusing {entry['repo']}/{entry['path']}")
            return dest, time.monotonic() - started, 0
        free = shutil.disk_usage(dest.parent).free
        if free < size + MARGIN:
            raise Fail(
                f"Not enough free space for {entry['repo']}/{entry['path']} in {root}: it needs "
                f"{size / 1e9:.1f} GB and the volume has {free / 1e9:.1f} GB free. Nothing is "
                "deleted from the volume to make room."
            )
        revision = urllib.parse.quote(entry["revision"], safe="")
        path = "/".join(urllib.parse.quote(p, safe="") for p in entry["path"].split("/"))
        url = f"https://{HOST}/{entry['repo']}/resolve/{revision}/{path}"
        part = dest.with_name(dest.name + ".part")
        digest = hashlib.sha256()
        done = 0
        last = time.monotonic()
        log(
            f"Downloading {entry['repo']}/{entry['path']} ({size / 1e9:.2f} GB) at {entry['revision'][:12]}"
        )
        try:
            with open_stream(url, token) as response, open(part, "wb") as out:
                while chunk := response.read(CHUNK):
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if time.monotonic() - last > 30:
                        last = time.monotonic()
                        log(f"  {entry['path']}: {done / size * 100 if size else 100:.0f}%")
            if done != size:
                raise Fail(f"{entry['path']} is {done} bytes, not the {size} bytes expected")
            if entry["sha256"] and digest.hexdigest() != entry["sha256"]:
                raise Fail(f"{entry['path']} doesn't have the expected SHA-256")
            os.replace(part, dest)
            if entry["sha256"]:
                dest.with_suffix(".verified").write_text(fingerprint(dest), encoding="ascii")
        except (OSError, urllib.error.URLError) as e:
            raise Fail(f"Couldn't download {entry['repo']}/{entry['path']}: {type(e).__name__} {e}")
        finally:
            if part.exists():
                part.unlink()
    seconds = time.monotonic() - started
    rate = size / 1e6 / max(seconds, 0.001)
    log(f"Downloaded {entry['repo']}/{entry['path']} in {seconds:.0f}s ({rate:.0f} MB/s)")
    return dest, seconds, size


def link_models(entries, blobs, session):
    """Links <session>/hf_models/<folder>/<name> to each file, and writes the model paths file."""
    view = session / "hf_models"
    folders = set()
    for entry, blob in zip(entries, blobs):
        target = view.joinpath(entry["directory"], *entry["name"].replace("\\", "/").split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        os.symlink(blob, target)
        folders.add(entry["directory"])
    paths = session / "hf_model_paths.yaml"
    section = {"base_path": str(view)}
    for folder in sorted(folders):
        section[folder] = folder + "/"
    # JSON is also valid YAML, and ComfyUI reads the file as YAML.
    paths.write_text(json.dumps({"hf_downloads": section}, indent=2), encoding="utf-8")
    return paths


def main(argv):
    started = time.monotonic()
    entries = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    if not entries:
        return 0
    session = Path(os.environ["COMFYUI_SESSION_DIR"])
    try:
        for entry in entries:
            check_entry(entry)
        root = cache_root(session)
        root.mkdir(parents=True, exist_ok=True)
        log(f"{len(entries)} models from Hugging Face into {root}")
        check_space(entries, root)
        token = read_token()
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda e: fetch(e, root, token), entries))
        paths = link_models(entries, [r[0] for r in results], session)
    except (Fail, OSError) as e:
        print("openjd_fail: " + redact(str(e)).replace("\n", " "), flush=True)
        return 1
    downloaded = sum(r[2] for r in results)
    reused = sum(1 for r in results if r[2] == 0)
    log(
        f"Model step done in {time.monotonic() - started:.0f}s: {downloaded / 1e9:.2f} GB "
        f"downloaded, {reused} of {len(entries)} models reused"
    )
    print(f"openjd_env: COMFYUI_HF_MODEL_PATHS={paths}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
