# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""
The script that the HuggingFaceModels job environment runs on the worker: the download list's
checks, the token that stays in the process, the reuse of files on the persistent volume.
"""

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import types
import urllib.error
from pathlib import Path
from typing import Any, Self

import pytest

from deadline.comfyui_submitter import hf_models

spec = importlib.util.spec_from_file_location("hf_download_under_test", hf_models.WORKER_SCRIPT)
assert spec and spec.loader
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

TOKEN = "hf_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
COMMIT = "d31e04067066d92c55ece2b01748dcc337725d7a"
DATA = b"model-bytes" * 1000


def entry(**changes: Any) -> dict[str, Any]:
    result = {
        "directory": "vae",
        "name": "ae.safetensors",
        "repo": "Comfy-Org/Flux-1-Schnell",
        "path": "vae/ae.safetensors",
        "revision": COMMIT,
        "size": len(DATA),
        "sha256": hashlib.sha256(DATA).hexdigest(),
    }
    result.update(changes)
    return result


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> None:
    worker.SECRETS.clear()
    for name in list(os.environ):
        if name.startswith("COMFYUI_HF_") or name == "DEADLINE_PERSISTENT_MOUNT":
            monkeypatch.delenv(name)


# --- the list is checked before it builds a path or a URL ---------------------------------------


def test_a_good_entry_passes() -> None:
    worker.check_entry(entry())
    worker.check_entry(entry(sha256="", name="sub/dir/x.safetensors", revision="refs/pr/3"))


@pytest.mark.parametrize(
    "changes",
    [
        {"repo": "../etc"},
        {"repo": "a/b/c"},
        {"repo": "a"},
        {"repo": "evil.example@a/b"},
        {"revision": "../x"},
        {"revision": "main/../../x"},
        {"revision": ""},
        {"path": "../../etc/passwd"},
        {"path": "/abs/x.safetensors"},
        {"path": "a//b"},
        {"name": "../x.safetensors"},
        {"name": "a\\..\\x.safetensors"},
        {"directory": "custom_nodes"},
        {"directory": "base_path"},
        {"directory": "a/b"},
        {"directory": ".."},
        {"size": -1},
        {"size": "10"},
        {"size": 1.5},
        {"sha256": "XYZ"},
        {"sha256": "A" * 64},
    ],
)
def test_an_entry_that_could_leave_its_folder_or_name_a_host_is_refused(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(worker.Fail):
        worker.check_entry(entry(**changes))


@pytest.mark.parametrize(
    "missing", ["repo", "revision", "path", "name", "directory", "size", "sha256"]
)
def test_an_entry_with_a_missing_field_is_refused(missing: str) -> None:
    broken = entry()
    del broken[missing]
    with pytest.raises(worker.Fail):
        worker.check_entry(broken)


@pytest.mark.parametrize("value", [None, "text", 3, [], ["a"]])
def test_an_entry_that_is_not_an_object_is_refused(value: Any) -> None:
    with pytest.raises(worker.Fail):
        worker.check_entry(value)


# --- the token -------------------------------------------------------------------------------------


class FakeClientError(Exception):
    def __init__(self, code: str):
        self.response = {"Error": {"Code": code}}


def install_fake_boto3(
    monkeypatch: pytest.MonkeyPatch, secret: Any = None, error: Exception | None = None
) -> list[dict[str, Any]]:
    """A boto3 whose Secrets Manager client returns the secret. Returns what was asked for."""
    asked: list[dict[str, Any]] = []

    class Client:
        def get_secret_value(self, SecretId: str) -> dict[str, str]:
            asked.append({"SecretId": SecretId})
            if error:
                raise error
            return {"SecretString": secret}

    def client(service: str, region_name: str | None = None) -> Client:
        asked.append({"service": service, "region": region_name})
        return Client()

    boto3 = types.ModuleType("boto3")
    boto3.client = client  # type: ignore[attr-defined]
    botocore = types.ModuleType("botocore")
    exceptions = types.ModuleType("botocore.exceptions")
    exceptions.ClientError = FakeClientError  # type: ignore[attr-defined]
    exceptions.BotoCoreError = type("BotoCoreError", (Exception,), {})  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "boto3", boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", exceptions)
    return asked


def test_the_token_is_read_from_the_default_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = install_fake_boto3(monkeypatch, json.dumps({"HF_TOKEN": TOKEN}))
    assert worker.read_token() == TOKEN
    assert {"SecretId": "deadline-cloud/comfyui/huggingface"} in asked
    assert {"service": "secretsmanager", "region": None} in asked


def test_the_secret_name_comes_from_the_queue_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMFYUI_HF_SECRET_NAME", "studio/hf")
    monkeypatch.setenv("COMFYUI_HF_SECRET_REGION", "eu-west-1")
    asked = install_fake_boto3(monkeypatch, TOKEN)
    # A secret that is a plain string, not JSON, works too.
    assert worker.read_token() == TOKEN
    assert {"SecretId": "studio/hf"} in asked
    assert {"service": "secretsmanager", "region": "eu-west-1"} in asked


def test_an_arn_decides_the_region_of_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:deadline-cloud/comfyui/huggingface-AbCdEf"
    monkeypatch.setenv("COMFYUI_HF_SECRET_NAME", arn)
    monkeypatch.setenv("COMFYUI_HF_SECRET_REGION", "eu-central-1")
    asked = install_fake_boto3(monkeypatch, json.dumps({"HF_TOKEN": TOKEN}))
    assert worker.read_token() == TOKEN
    assert {"service": "secretsmanager", "region": "us-east-2"} in asked


@pytest.mark.parametrize("code", ["ResourceNotFoundException", "AccessDeniedException"])
def test_without_the_secret_models_download_without_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], code: str
) -> None:
    install_fake_boto3(monkeypatch, error=FakeClientError(code))
    assert worker.read_token() is None
    out = capsys.readouterr().out
    assert code in out and "without a token" in out
    assert "openjd_fail" not in out


@pytest.mark.parametrize(
    "secret",
    [
        "",
        "{}",
        '{"HF_TOKEN": ""}',
        '{"HF_TOKEN": 5}',
        '{"HF_TOKEN": "has space in it"}',
        "[1]",
        "null",
        "tok\nen\nbreak",
    ],
)
def test_a_secret_without_a_usable_token_is_not_used(
    monkeypatch: pytest.MonkeyPatch, secret: str
) -> None:
    install_fake_boto3(monkeypatch, secret)
    assert worker.read_token() is None
    assert worker.SECRETS == []


def test_an_empty_secret_name_turns_the_token_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMFYUI_HF_SECRET_NAME", "")
    asked = install_fake_boto3(monkeypatch, TOKEN)
    assert worker.read_token() is None
    assert asked == []


def without_boto3(monkeypatch: pytest.MonkeyPatch, aws: str | None = "/usr/bin/aws") -> None:
    """The conda environment of the comfy package: no boto3, and the aws CLI of the worker image."""
    monkeypatch.setitem(sys.modules, "boto3", None)
    monkeypatch.setattr(worker.shutil, "which", lambda name: aws if name == "aws" else None)


def fake_aws(monkeypatch: pytest.MonkeyPatch, stdout: str = "", stderr: str = "", code: int = 0):
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        assert kwargs["capture_output"] and kwargs["stdin"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(command, code, stdout, stderr)

    monkeypatch.setattr(worker.subprocess, "run", run)
    return commands


def test_without_boto3_the_aws_cli_reads_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    without_boto3(monkeypatch)
    commands = fake_aws(monkeypatch, stdout=json.dumps({"HF_TOKEN": TOKEN}) + "\n")
    assert worker.read_token() == TOKEN
    [command] = commands
    assert command[:4] == ["/usr/bin/aws", "secretsmanager", "get-secret-value", "--secret-id"]
    assert command[4] == "deadline-cloud/comfyui/huggingface"
    assert "--region" not in command
    # The command line holds the secret's name, never its value.
    assert TOKEN not in " ".join(command)


def test_the_aws_cli_gets_the_region_of_the_secrets_arn(monkeypatch: pytest.MonkeyPatch) -> None:
    arn = "arn:aws:secretsmanager:us-east-2:123456789012:secret:hf-AbCdEf"
    monkeypatch.setenv("COMFYUI_HF_SECRET_NAME", arn)
    without_boto3(monkeypatch)
    commands = fake_aws(monkeypatch, stdout=TOKEN)
    assert worker.read_token() == TOKEN
    [command] = commands
    assert command[command.index("--region") + 1] == "us-east-2"
    assert command[command.index("--secret-id") + 1] == arn


@pytest.mark.parametrize(
    "stderr, shown",
    [
        (
            "\nAn error occurred (ResourceNotFoundException) when calling the GetSecretValue",
            "ResourceNotFoundException",
        ),
        (
            "An error occurred (AccessDeniedException) when calling: User is not authorized",
            "AccessDeniedException",
        ),
        ("Unable to locate credentials", "exit 254"),
    ],
)
def test_an_aws_cli_error_downloads_without_a_token_and_shows_only_its_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stderr: str, shown: str
) -> None:
    without_boto3(monkeypatch)
    fake_aws(monkeypatch, stderr=stderr, code=254)
    assert worker.read_token() is None
    out = capsys.readouterr().out
    assert shown in out and "not authorized" not in out and "openjd_fail" not in out


def test_neither_boto3_nor_the_aws_cli_downloads_without_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    without_boto3(monkeypatch, aws=None)
    assert worker.read_token() is None
    assert "Neither boto3 nor the aws CLI" in capsys.readouterr().out


def test_an_aws_cli_that_cannot_run_downloads_without_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    without_boto3(monkeypatch)

    def run(*args: Any, **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired("aws", 60)

    monkeypatch.setattr(worker.subprocess, "run", run)
    assert worker.read_token() is None


def test_no_message_can_show_the_token(capsys: pytest.CaptureFixture[str]) -> None:
    worker.SECRETS.append(TOKEN)
    worker.log(f"Failed with Authorization: Bearer {TOKEN}")
    assert TOKEN not in capsys.readouterr().out
    assert TOKEN not in worker.redact(f"x{TOKEN}y")


def test_log_lines_cannot_write_openjd_commands(capsys: pytest.CaptureFixture[str]) -> None:
    worker.log("name\nopenjd_env: LD_PRELOAD=/tmp/x\nopenjd_fail: no")
    [line] = capsys.readouterr().out.splitlines()
    assert line.startswith("hf: ")


# --- where the files go ---------------------------------------------------------------------------


def test_the_persistent_volume_is_used_when_it_is_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEADLINE_PERSISTENT_MOUNT", str(tmp_path / "mnt"))
    (tmp_path / "mnt").mkdir()
    assert worker.cache_root(tmp_path / "session") == tmp_path / "mnt" / "hf-models"


def test_a_cache_folder_setting_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMFYUI_HF_CACHE_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("DEADLINE_PERSISTENT_MOUNT", str(tmp_path))
    assert worker.cache_root(tmp_path / "session") == tmp_path / "elsewhere"


def test_without_a_persistent_volume_the_session_holds_the_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEADLINE_PERSISTENT_MOUNT", str(tmp_path / "missing"))
    assert worker.cache_root(tmp_path / "session") == tmp_path / "session" / "hf-models"
    assert "aren't reused" in capsys.readouterr().out


# --- downloading --------------------------------------------------------------------------------------


class Response(io.BytesIO):
    def __enter__(self) -> Self:
        return self


def stream_of(data: bytes, calls: list[tuple[str, str | None]]):
    def open_stream(url: str, token: str | None) -> Response:
        calls.append((url, token))
        return Response(data)

    return open_stream


def test_a_model_downloads_once_and_the_next_job_reuses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    root = tmp_path / "persistent" / "hf-models"
    path, _, downloaded = worker.fetch(entry(), root, TOKEN)
    assert path == root / "Comfy-Org" / "Flux-1-Schnell" / COMMIT / "vae" / "ae.safetensors"
    assert path.read_bytes() == DATA and downloaded == len(DATA)
    # The URL names the pinned commit, not main.
    assert calls == [
        (
            f"https://huggingface.co/Comfy-Org/Flux-1-Schnell/resolve/{COMMIT}/vae/ae.safetensors",
            TOKEN,
        )
    ]
    assert path.samefile(worker.cache_path(entry(), root))
    again, _, downloaded = worker.fetch(entry(), root, TOKEN)
    assert again == path and downloaded == 0
    assert len(calls) == 1


def test_a_file_of_the_wrong_size_on_the_volume_is_downloaded_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    root = tmp_path / "hf-models"
    path = root.joinpath("Comfy-Org", "Flux-1-Schnell", COMMIT, "vae", "ae.safetensors")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"cut short")
    worker.fetch(entry(), root, None)
    assert path.read_bytes() == DATA and len(calls) == 1


def test_a_later_revision_shares_verified_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    root = tmp_path / "hf-models"
    first, _, _ = worker.fetch(entry(), root, None)
    second, _, _ = worker.fetch(entry(revision="a" * 40), root, None)
    assert first != second and first.samefile(second) and len(calls) == 1


def test_verified_blob_is_reused_without_hashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    model = entry()
    first, _, _ = worker.fetch(model, tmp_path, None)
    monkeypatch.setattr(worker.hashlib, "sha256", lambda: pytest.fail("rehashed verified blob"))
    second, _, downloaded = worker.fetch(model, tmp_path, None)
    assert second.samefile(first) and downloaded == 0 and len(calls) == 1


def test_wrong_content_of_the_right_size_is_replaced(tmp_path, monkeypatch):
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    path, _, _ = worker.fetch(entry(), tmp_path, None)
    path.write_bytes(b"x" * len(DATA))
    os.utime(path, (1, 1))
    repaired, _, _ = worker.fetch(entry(), tmp_path, None)
    assert repaired.read_bytes() == DATA and len(calls) == 2


def test_budget_counts_missing_digests_once(tmp_path, monkeypatch):
    monkeypatch.setattr(
        worker.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=worker.MARGIN + len(DATA))
    )
    worker.check_space([entry(), entry(revision="a" * 40)], tmp_path)
    with pytest.raises(worker.Fail, match="Not enough free space"):
        worker.check_space([entry(), entry(sha256="0" * 64)], tmp_path)


def test_no_digest_keeps_revisions_separate(tmp_path, monkeypatch):
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    worker.fetch(entry(sha256=""), tmp_path, None)
    worker.fetch(entry(sha256="", revision="a" * 40), tmp_path, None)
    assert len(calls) == 2


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"size": len(DATA) + 1}, "bytes, not the"),
        ({"sha256": "0" * 64}, "SHA-256"),
    ],
)
def test_a_download_that_does_not_match_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: dict[str, Any], message: str
) -> None:
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, []))
    root = tmp_path / "hf-models"
    with pytest.raises(worker.Fail, match=message):
        worker.fetch(entry(**bad), root, None)
    left = [p.name for p in root.rglob("*") if p.is_file()]
    assert len(left) == 1 and left[0].endswith(".lock")


def test_a_full_volume_stops_the_job_and_deletes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    monkeypatch.setattr(
        worker.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=len(DATA) // 2)
    )
    root = tmp_path / "hf-models"
    old = root / "Other" / "Repo" / COMMIT / "old.safetensors"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"older model")
    with pytest.raises(worker.Fail, match="Not enough free space.*Nothing is deleted"):
        worker.fetch(entry(), root, None)
    assert calls == [] and old.read_bytes() == b"older model"


def test_a_disk_error_while_writing_is_reported_and_leaves_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing(io.BytesIO):
        def __enter__(self) -> Self:
            return self

        def read(self, size: int | None = -1) -> bytes:
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(worker, "open_stream", lambda url, token: Failing())
    root = tmp_path / "hf-models"
    with pytest.raises(worker.Fail, match="No space left"):
        worker.fetch(entry(), root, None)
    assert all(p.suffix == ".lock" for p in root.rglob("*") if p.is_file())


# --- redirects: the token goes to huggingface.co only ------------------------------------------------


class RedirectingOpener:
    def __init__(self, steps: list[Any]):
        self.steps = steps
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: float = 0) -> Any:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def redirect(location: str, code: int = 302) -> urllib.error.HTTPError:
    message = __import__("email.message").message.Message()
    message["Location"] = location
    return urllib.error.HTTPError("https://huggingface.co/x", code, "Found", message, None)


def test_the_token_is_not_sent_to_the_cdn_the_file_redirects_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = RedirectingOpener(
        [
            redirect("https://cas-bridge.xethub.hf.co/signed/abc?X-Amz-Signature=1"),
            "the file",
        ]
    )
    monkeypatch.setattr(worker, "OPENER", opener)
    assert worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", TOKEN) == "the file"
    first, second = opener.requests
    assert first.get_header("Authorization") == "Bearer " + TOKEN
    assert second.full_url.startswith("https://cas-bridge.xethub.hf.co/")
    assert not second.has_header("Authorization")


def test_a_relative_redirect_stays_on_huggingface_with_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = RedirectingOpener([redirect("/a/b/resolve/c/real.sft"), "the file"])
    monkeypatch.setattr(worker, "OPENER", opener)
    worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", TOKEN)
    assert opener.requests[1].full_url == "https://huggingface.co/a/b/resolve/c/real.sft"
    assert opener.requests[1].get_header("Authorization") == "Bearer " + TOKEN


def test_a_redirect_to_plain_http_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "OPENER", RedirectingOpener([redirect("http://cdn.example/f")]))
    with pytest.raises(worker.Fail, match="isn't https"):
        worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", TOKEN)


def test_a_redirect_loop_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        worker, "OPENER", RedirectingOpener([redirect("https://huggingface.co/loop")] * 10)
    )
    with pytest.raises(worker.Fail, match="too many times"):
        worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", None)


@pytest.mark.parametrize("code", [401, 403])
def test_a_gated_repo_without_a_token_says_where_the_token_goes(
    monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    error = urllib.error.HTTPError("https://huggingface.co/x", code, "no", {}, None)  # type: ignore[arg-type]
    monkeypatch.setattr(worker, "OPENER", RedirectingOpener([error]))
    with pytest.raises(worker.Fail, match="needs a token"):
        worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", None)


def test_a_refused_download_with_a_token_does_not_blame_the_missing_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = urllib.error.HTTPError("https://huggingface.co/x", 403, "no", {}, None)  # type: ignore[arg-type]
    monkeypatch.setattr(worker, "OPENER", RedirectingOpener([error]))
    with pytest.raises(worker.Fail) as raised:
        worker.open_stream("https://huggingface.co/a/b/resolve/c/f.sft", TOKEN)
    assert "needs a token" not in str(raised.value) and TOKEN not in str(raised.value)


# --- the model paths file -----------------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="Linking needs a privilege on Windows")
def test_the_models_are_linked_under_the_names_the_workflow_loads(tmp_path: Path) -> None:
    blob = tmp_path / "blobs" / "ae.safetensors"
    blob.parent.mkdir()
    blob.write_bytes(DATA)
    entries = [
        entry(name="renamed.safetensors"),
        entry(directory="loras", name="style/x.safetensors"),
    ]
    paths = worker.link_models(entries, [blob, blob], tmp_path / "session")
    view = tmp_path / "session" / "hf_models"
    assert (view / "vae" / "renamed.safetensors").read_bytes() == DATA
    assert (view / "loras" / "style" / "x.safetensors").is_symlink()
    assert json.loads(paths.read_text()) == {
        "hf_downloads": {"base_path": str(view), "loras": "loras/", "vae": "vae/"}
    }


@pytest.mark.skipif(os.name == "nt", reason="Linking needs a privilege on Windows")
def test_a_whole_session_downloads_links_and_hands_the_paths_to_comfyui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    session = tmp_path / "session"
    session.mkdir()
    volume = tmp_path / "persistent"
    volume.mkdir()
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps([entry()]))
    monkeypatch.setenv("COMFYUI_SESSION_DIR", str(session))
    monkeypatch.setenv("DEADLINE_PERSISTENT_MOUNT", str(volume))
    install_fake_boto3(monkeypatch, json.dumps({"HF_TOKEN": TOKEN}))
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    environment_before = dict(os.environ)

    assert worker.main(["x", str(listing)]) == 0
    first = capsys.readouterr().out
    assert worker.main(["x", str(listing)]) == 0
    second = capsys.readouterr().out

    paths = session / "hf_model_paths.yaml"
    assert f"openjd_env: COMFYUI_HF_MODEL_PATHS={paths}" in first
    assert "1 of 1 models reused" not in first and "1 of 1 models reused" in second
    assert len(calls) == 1
    # The token is used for the request, and appears nowhere the job or its log could show it.
    assert calls[0][1] == TOKEN
    assert TOKEN not in first + second
    assert TOKEN not in json.dumps(dict(os.environ)) and dict(os.environ) == environment_before
    assert TOKEN not in paths.read_text()
    assert [line for line in (first + second).splitlines() if line.startswith("openjd_")] == [
        f"openjd_env: COMFYUI_HF_MODEL_PATHS={paths}"
    ] * 2


def test_main_checks_total_space_before_first_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps([entry(), entry(name="other.safetensors", sha256="0" * 64)]))
    monkeypatch.setenv("COMFYUI_SESSION_DIR", str(tmp_path))
    monkeypatch.setenv("COMFYUI_HF_CACHE_DIR", str(tmp_path / "hf"))
    install_fake_boto3(monkeypatch, TOKEN)
    # Either file fits by itself. Starting the first transfer would waste bandwidth.
    monkeypatch.setattr(
        worker.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=worker.MARGIN + len(DATA))
    )
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(worker, "open_stream", stream_of(DATA, calls))
    assert worker.main(["x", str(listing)]) == 1
    assert "openjd_fail: Not enough free space" in capsys.readouterr().out
    assert not calls


def test_an_empty_list_does_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listing = tmp_path / "list.json"
    listing.write_text("[]")
    # No session, no boto3: an empty list must not need either.
    monkeypatch.delenv("COMFYUI_SESSION_DIR", raising=False)
    monkeypatch.setitem(sys.modules, "boto3", None)
    assert worker.main(["x", str(listing)]) == 0
    assert capsys.readouterr().out == ""


def test_a_failed_download_fails_the_job_with_a_message_that_has_no_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    session = tmp_path / "session"
    session.mkdir()
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps([entry()]))
    monkeypatch.setenv("COMFYUI_SESSION_DIR", str(session))
    monkeypatch.setenv("COMFYUI_HF_CACHE_DIR", str(tmp_path / "hf"))
    install_fake_boto3(monkeypatch, json.dumps({"HF_TOKEN": TOKEN}))

    def refuse(url: str, token: str | None) -> Response:
        raise worker.Fail(f"Hugging Face refused with Bearer {token}")

    monkeypatch.setattr(worker, "open_stream", refuse)
    assert worker.main(["x", str(listing)]) == 1
    out = capsys.readouterr().out
    assert out.count("openjd_fail: ") == 1 and TOKEN not in out


def test_an_entry_that_is_not_valid_fails_the_job_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    listing = tmp_path / "list.json"
    listing.write_text(json.dumps([entry(path="../../x")]))
    monkeypatch.setenv("COMFYUI_SESSION_DIR", str(tmp_path))
    assert worker.main(["x", str(listing)]) == 1
    assert "openjd_fail: The download list has an entry that isn't valid" in capsys.readouterr().out
