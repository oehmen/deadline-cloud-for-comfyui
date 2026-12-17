# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
"""The rule that decides which local models the worker downloads from Hugging Face, and the list."""

import copy
import email.message
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest
import yaml
from openjd.model import decode_job_template

from deadline.comfyui_submitter import hf_models, submit
from deadline.comfyui_submitter.hf_models import HFRef, HFRemote

COMMIT = "d31e04067066d92c55ece2b01748dcc337725d7a"
SHA = "ead426278b49030e9da5df862994f25ce94ab2ee4df38b556ddddb3db093bf72"
URL = "https://huggingface.co/Comfy-Org/Flux-1-Schnell/resolve/main/vae/ae.safetensors"


def headers(**values: str) -> email.message.Message:
    message = email.message.Message()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


def remote(size: int = 10, sha256: str | None = SHA, commit: str = COMMIT) -> HFRemote:
    return HFRemote(size, sha256, commit)


# --- parse_hf_url ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url, expected",
    [
        (URL, HFRef("Comfy-Org/Flux-1-Schnell", "main", "vae/ae.safetensors")),
        (
            "https://huggingface.co/a/b/resolve/" + COMMIT + "/model.safetensors",
            HFRef("a/b", COMMIT, "model.safetensors"),
        ),
        # The download=true that the Hugging Face page adds to its links is ignored.
        (
            "https://huggingface.co/a/b/resolve/main/f.safetensors?download=true",
            HFRef("a/b", "main", "f.safetensors"),
        ),
        ("https://HuggingFace.co/a/b/resolve/main/f.sft", HFRef("a/b", "main", "f.sft")),
        # A slash in the revision is written %2F. Only pull request revisions have one.
        (
            "https://huggingface.co/a/b/resolve/refs%2Fpr%2F7/f.sft",
            HFRef("a/b", "refs/pr/7", "f.sft"),
        ),
        (
            "https://huggingface.co/a/b/resolve/v1.0/split_files/vae/a%20b.safetensors",
            HFRef("a/b", "v1.0", "split_files/vae/a b.safetensors"),
        ),
        (
            "https://huggingface.co:443/a/b/resolve/main/f.sft",
            HFRef("a/b", "main", "f.sft"),
        ),
    ],
)
def test_a_resolve_url_of_a_model_repo_qualifies(url: str, expected: HFRef) -> None:
    assert hf_models.parse_hf_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        # Not https, or not huggingface.co exactly.
        "http://huggingface.co/a/b/resolve/main/f.sft",
        "https://hf.co/a/b/resolve/main/f.sft",
        "https://huggingface.co.evil.example/a/b/resolve/main/f.sft",
        "https://evil.example/huggingface.co/a/b/resolve/main/f.sft",
        "https://user:pw@huggingface.co/a/b/resolve/main/f.sft",
        "https://huggingface.co@evil.example/a/b/resolve/main/f.sft",
        "https://huggingface.co:8443/a/b/resolve/main/f.sft",
        "https://cdn-lfs.huggingface.co/a/b/resolve/main/f.sft",
        # Not a model file URL.
        "https://huggingface.co/datasets/a/b/resolve/main/f.sft",
        "https://huggingface.co/spaces/a/b/resolve/main/f.sft",
        "https://huggingface.co/a/b/blob/main/f.sft",
        "https://huggingface.co/a/b/tree/main",
        "https://huggingface.co/a/b/resolve/main",
        "https://huggingface.co/a/b/resolve/main/",
        "https://huggingface.co/api/models/a/b/resolve/main/f.sft",
        "https://huggingface.co/a/b",
        "https://huggingface.co/a/b/resolve/main/f.sft#frag",
        # A way out of the repo, or a name that isn't one.
        "https://huggingface.co/a/b/resolve/main/../f.sft",
        "https://huggingface.co/a/b/resolve/main/%2e%2e/f.sft",
        "https://huggingface.co/a/b/resolve/main/x//f.sft",
        "https://huggingface.co/a/b/resolve/main/x%5Cf.sft",
        "https://huggingface.co/a/b/resolve/..%2Fc/f.sft",
        "https://huggingface.co/a/b/resolve/main%0A/f.sft",
        "https://huggingface.co/-a/b/resolve/main/f.sft",
        "https://huggingface.co/a/b c/resolve/main/f.sft",
        "",
        "not a url",
        None,
        42,
    ],
)
def test_anything_else_is_not_downloaded(url: Any) -> None:
    assert hf_models.parse_hf_url(url) is None


def test_resolve_url_quotes_each_part_and_can_pin_the_commit() -> None:
    ref = HFRef("a/b", "main", "dir/a b#c.safetensors")
    assert (
        hf_models.resolve_url(ref)
        == "https://huggingface.co/a/b/resolve/main/dir/a%20b%23c.safetensors"
    )
    assert hf_models.resolve_url(ref, COMMIT).split("/resolve/")[1].startswith(COMMIT + "/")
    assert hf_models.parse_hf_url(hf_models.resolve_url(ref)) == ref


# --- HEAD request ---------------------------------------------------------------------------


def test_lfs_headers_give_size_sha256_and_commit() -> None:
    result = hf_models._remote_from_headers(
        headers(
            X_Repo_Commit=COMMIT,
            X_Linked_Size="17236328572",
            X_Linked_Etag=f'"{SHA}"',
            Content_Length="1234",
        )
    )
    # The linked size is the file's, the content length is the redirect's.
    assert result == HFRemote(17236328572, SHA, COMMIT)


def test_a_file_outside_lfs_has_a_size_but_no_sha256() -> None:
    result = hf_models._remote_from_headers(
        headers(
            X_Repo_Commit=COMMIT,
            Content_Length="512",
            # A git blob hash, 40 hex digits: not comparable with a SHA-256.
            ETag='"' + "a" * 40 + '"',
        )
    )
    assert result == HFRemote(512, None, COMMIT)


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"X_Linked_Size": "10"},
        {"X_Repo_Commit": COMMIT},
        {"X_Repo_Commit": "main", "X_Linked_Size": "10"},
        {"X_Repo_Commit": COMMIT, "X_Linked_Size": "ten"},
        {"X_Repo_Commit": COMMIT, "X_Linked_Size": "-1"},
    ],
)
def test_headers_without_a_size_and_a_commit_say_nothing(values: dict[str, str]) -> None:
    assert hf_models._remote_from_headers(headers(**values)) is None


class FakeOpener:
    def __init__(self, outcome: Exception | email.message.Message):
        self.outcome = outcome
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: float = 0) -> Any:
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        outcome = self.outcome

        class Response:
            headers = outcome

            def close(self) -> None:
                pass

        return Response()


def http_error(code: int, **values: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, code, "x", headers(**values), None)


def test_head_reads_the_redirect_that_huggingface_answers_for_an_lfs_file() -> None:
    opener = FakeOpener(
        http_error(302, X_Repo_Commit=COMMIT, X_Linked_Size="10", X_Linked_Etag=f'"{SHA}"')
    )
    ref = HFRef("Comfy-Org/Flux-1-Schnell", "main", "vae/ae.safetensors")
    assert hf_models.head_remote(ref, opener=opener) == remote(10)
    [request] = opener.requests
    assert request.get_method() == "HEAD"
    assert request.full_url == URL
    assert not request.has_header("Authorization")


class SequenceOpener:
    """Answers each request with the next outcome."""

    def __init__(self, *outcomes: Exception | email.message.Message):
        self.outcomes = list(outcomes)
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: float = 0) -> Any:
        self.requests.append(request)
        return FakeOpener(self.outcomes.pop(0)).open(request)


def test_head_follows_the_redirect_of_a_renamed_repo_and_reports_the_new_place() -> None:
    opener = SequenceOpener(
        http_error(307, Location="/new-org/new-name/resolve/main/f.sft"),
        http_error(302, X_Repo_Commit=COMMIT, X_Linked_Size="10", X_Linked_Etag=f'"{SHA}"'),
    )
    old = HFRef("old-org/old-name", "main", "f.sft")
    result = hf_models.head_remote(old, "hf_secret123", opener=opener)
    assert result == HFRemote(10, SHA, COMMIT, HFRef("new-org/new-name", "main", "f.sft"))
    assert [r.full_url for r in opener.requests] == [
        "https://huggingface.co/old-org/old-name/resolve/main/f.sft",
        "https://huggingface.co/new-org/new-name/resolve/main/f.sft",
    ]
    assert all(r.get_header("Authorization") == "Bearer hf_secret123" for r in opener.requests)


def test_the_list_names_the_repo_the_file_moved_to() -> None:
    old = HFRef("old-org/old-name", "main", "f.sft")
    moved = HFRef("new-org/new-name", "main", "dir/f.sft")
    entry = hf_models.entry_for("vae", "f.sft", old, HFRemote(10, SHA, COMMIT, moved))
    assert (entry["repo"], entry["path"], entry["revision"]) == (
        "new-org/new-name",
        "dir/f.sft",
        COMMIT,
    )


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/a/b/resolve/main/f.sft",
        "http://huggingface.co/a/b/resolve/main/f.sft",
        "https://huggingface.co/a/b/tree/main",
        "//evil.example/a/b/resolve/main/f.sft",
    ],
)
def test_head_does_not_follow_a_redirect_to_anything_but_a_huggingface_file(location: str) -> None:
    opener = SequenceOpener(http_error(307, Location=location))
    assert (
        hf_models.head_remote(HFRef("a/b", "main", "f.sft"), "hf_secret123", opener=opener) is None
    )
    assert len(opener.requests) == 1


def test_head_gives_up_on_a_chain_of_moves() -> None:
    moves = [http_error(307, Location=f"/o/r{i}/resolve/main/f.sft") for i in range(10)]
    opener = SequenceOpener(*moves)
    assert hf_models.head_remote(HFRef("a/b", "main", "f.sft"), opener=opener) is None
    assert len(opener.requests) == 4


def test_head_sends_the_token_to_huggingface_only_in_a_header() -> None:
    opener = FakeOpener(headers(X_Repo_Commit=COMMIT, Content_Length="3"))
    result = hf_models.head_remote(HFRef("a/b", "main", "f.sft"), "hf_secret123", opener=opener)
    assert result == HFRemote(3, None, COMMIT)
    [request] = opener.requests
    assert request.get_header("Authorization") == "Bearer hf_secret123"
    assert "hf_secret123" not in request.full_url


@pytest.mark.parametrize(
    "error",
    [
        http_error(401),
        http_error(404),
        http_error(500),
        urllib.error.URLError("no network"),
        OSError(),
    ],
)
def test_head_that_fails_says_nothing(error: Exception) -> None:
    assert hf_models.head_remote(HFRef("a/b", "main", "f.sft"), opener=FakeOpener(error)) is None


# --- the matching rule ------------------------------------------------------------------------


@pytest.fixture
def local(tmp_path: Path) -> Path:
    path = tmp_path / "ae.safetensors"
    path.write_bytes(b"0123456789")
    return path


SHA_OF_LOCAL = "84d89877f0d4041efb6bf91a16f0248f2fd573e6af05c19f96bedb9f882f7882"


def test_size_mode_matches_on_the_size_alone(local: Path) -> None:
    assert hf_models.matches(local, remote(10, sha256="0" * 64), "size")
    assert hf_models.matches(local, remote(10, sha256=None), "size")
    assert not hf_models.matches(local, remote(11), "size")
    assert not hf_models.matches(local, remote(9), "size")


def test_sha256_mode_needs_the_size_and_the_hash_to_match(local: Path) -> None:
    assert hf_models.matches(local, remote(10, SHA_OF_LOCAL), "sha256")
    assert not hf_models.matches(local, remote(10, SHA), "sha256")
    assert not hf_models.matches(local, remote(11, SHA_OF_LOCAL), "sha256")


def test_sha256_mode_does_not_match_a_file_with_no_sha256_to_compare(local: Path) -> None:
    assert not hf_models.matches(local, remote(10, None), "sha256")


@pytest.mark.parametrize("mode", ["off", "", "md5", "SIZE"])
def test_other_modes_never_match(local: Path, mode: str) -> None:
    assert not hf_models.matches(local, remote(10, SHA_OF_LOCAL), mode)


def test_a_file_that_cannot_be_read_does_not_match(tmp_path: Path) -> None:
    assert not hf_models.matches(tmp_path / "missing.safetensors", remote(10), "size")


def test_the_hash_of_an_unchanged_file_is_read_once(local: Path, tmp_path: Path) -> None:
    cache_file = tmp_path / "cache.json"
    cache = hf_models.HashCache(cache_file)
    assert cache.sha256(local) == SHA_OF_LOCAL
    cache.save()
    reads = []
    original_open = open

    def counting_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if str(file) == str(local):
            reads.append(file)
        return original_open(file, *args, **kwargs)

    # A new cache, as after ComfyUI restarts, loads the saved hash instead of reading the file.
    import builtins

    builtins.open, saved = counting_open, builtins.open
    try:
        assert hf_models.HashCache(cache_file).sha256(local) == SHA_OF_LOCAL
        assert reads == []
        # A file with another size is hashed again.
        local.write_bytes(b"01234567890")
        assert hf_models.HashCache(cache_file).sha256(local) != SHA_OF_LOCAL
        assert len(reads) == 1
    finally:
        builtins.open = saved


def test_a_broken_hash_cache_file_is_ignored(local: Path, tmp_path: Path) -> None:
    cache_file = tmp_path / "cache.json"
    cache_file.write_text("{not json")
    assert hf_models.HashCache(cache_file).sha256(local) == SHA_OF_LOCAL


# --- the matching mode setting ----------------------------------------------------------------


def test_the_default_mode_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(hf_models.MATCH_ENV_VAR, raising=False)
    assert hf_models.match_mode() == "off"
    assert hf_models.match_mode({}) == "off"


def test_the_environment_variable_beats_the_config_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(hf_models.MATCH_ENV_VAR, "off")
    assert hf_models.match_mode({"huggingface_match": "sha256"}) == "off"
    monkeypatch.delenv(hf_models.MATCH_ENV_VAR)
    assert hf_models.match_mode({"huggingface_match": " SHA256 "}) == "sha256"


def test_an_unknown_mode_falls_back_to_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(hf_models.MATCH_ENV_VAR, "crc32")
    assert hf_models.match_mode() == "off"


# --- the download list ------------------------------------------------------------------------


def models(tmp_path: Path, **files: bytes) -> tuple[dict[str, Path], dict[str, str]]:
    found, directories = {}, {}
    for key, data in files.items():
        directory, name = key.split("__", 1)
        path = tmp_path / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        found[f"{directory}/{name}"] = path
        directories[f"{directory}/{name}"] = directory
    return found, directories


def fake_head(answers: dict[str, HFRemote | None]):
    calls: list[str] = []

    def head(ref: HFRef, token: str | None) -> HFRemote | None:
        calls.append(ref.path)
        return answers.get(ref.path)

    head.calls = calls  # type: ignore[attr-defined]
    return head


def test_a_matching_model_goes_in_the_list_with_the_commit_not_the_branch(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__ae_safetensors=b"0123456789")
    key = "vae/ae_safetensors"
    head = fake_head({"vae/ae.safetensors": remote(10)})
    entries, skipped = hf_models.plan_downloads(found, directories, {key: URL}, "size", head=head)
    assert skipped == {}
    assert entries == [
        {
            "directory": "vae",
            "name": "ae_safetensors",
            "repo": "Comfy-Org/Flux-1-Schnell",
            "path": "vae/ae.safetensors",
            "revision": COMMIT,
            "size": 10,
            "sha256": SHA,
        }
    ]
    assert entries[0]["revision"] != "main"


def test_a_model_of_another_size_stays_attached_and_says_why(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__ae_safetensors=b"0123456789")
    key = "vae/ae_safetensors"
    entries, skipped = hf_models.plan_downloads(
        found, directories, {key: URL}, "size", head=fake_head({"vae/ae.safetensors": remote(11)})
    )
    assert entries == []
    assert "differs" in skipped[key]


def test_a_model_that_huggingface_does_not_report_stays_attached(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__ae_safetensors=b"0123456789")
    entries, skipped = hf_models.plan_downloads(
        found, directories, {"vae/ae_safetensors": URL}, "size", head=fake_head({})
    )
    assert entries == []
    assert list(skipped) == ["vae/ae_safetensors"]


def test_models_without_a_huggingface_url_are_not_asked_about(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__a_sft=b"01", loras__b_sft=b"01", unet__c_sft=b"01")
    head = fake_head({})
    entries, skipped = hf_models.plan_downloads(
        found,
        directories,
        {
            "vae/a_sft": "https://civitai.com/api/download/models/1",
            "loras/b_sft": "https://huggingface.co/datasets/a/b/resolve/main/b.sft",
            # No URL for unet/c_sft.
        },
        "size",
        head=head,
    )
    assert (entries, skipped, head.calls) == ([], {}, [])  # type: ignore[attr-defined]


def test_mode_off_attaches_everything_without_a_request(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__ae_safetensors=b"0123456789")
    head = fake_head({"vae/ae.safetensors": remote(10)})
    assert hf_models.plan_downloads(
        found, directories, {"vae/ae_safetensors": URL}, "off", head=head
    ) == ([], {})
    assert head.calls == []  # type: ignore[attr-defined]


def test_sha256_mode_keeps_a_model_with_the_right_size_and_the_wrong_hash(tmp_path: Path) -> None:
    found, directories = models(tmp_path, vae__ae_safetensors=b"0123456789")
    key = "vae/ae_safetensors"
    head = fake_head({"vae/ae.safetensors": remote(10, SHA)})
    entries, skipped = hf_models.plan_downloads(
        found, directories, {key: URL}, "sha256", cache=hf_models.HashCache(), head=head
    )
    assert entries == []
    assert "sha256" in skipped[key]
    head = fake_head({"vae/ae.safetensors": remote(10, SHA_OF_LOCAL)})
    entries, _ = hf_models.plan_downloads(
        found, directories, {key: URL}, "sha256", cache=hf_models.HashCache(), head=head
    )
    assert [e["sha256"] for e in entries] == [SHA_OF_LOCAL]


def test_the_list_is_sorted_and_asks_once_per_model(tmp_path: Path) -> None:
    found, directories = models(
        tmp_path, vae__z_sft=b"01", checkpoints__a_sft=b"01", loras__m_sft=b"01"
    )
    urls = {
        "vae/z_sft": "https://huggingface.co/o/r/resolve/main/z.sft",
        "checkpoints/a_sft": "https://huggingface.co/o/r/resolve/main/sub/a.sft",
        "loras/m_sft": "https://huggingface.co/o/r/resolve/main/m.sft",
    }
    head = fake_head({p: remote(2) for p in ("z.sft", "sub/a.sft", "m.sft")})
    entries, _ = hf_models.plan_downloads(found, directories, urls, "size", head=head)
    assert [(e["directory"], e["name"]) for e in entries] == [
        ("checkpoints", "a_sft"),
        ("loras", "m_sft"),
        ("vae", "z_sft"),
    ]
    assert sorted(head.calls) == ["m.sft", "sub/a.sft", "z.sft"]  # type: ignore[attr-defined]


def test_a_model_in_a_subfolder_keeps_its_name_in_the_list(tmp_path: Path) -> None:
    path = tmp_path / "loras" / "style" / "x.safetensors"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"01")
    entries, _ = hf_models.plan_downloads(
        {"loras/style/x.safetensors": path},
        {"loras/style/x.safetensors": "loras"},
        {"loras/style/x.safetensors": "https://huggingface.co/o/r/resolve/main/x.safetensors"},
        "size",
        head=fake_head({"x.safetensors": remote(2)}),
    )
    assert [(e["directory"], e["name"], e["path"]) for e in entries] == [
        ("loras", "style/x.safetensors", "x.safetensors")
    ]


@pytest.mark.parametrize(
    "directory, name, valid",
    [
        ("vae", "ae.safetensors", True),
        ("text_encoders", "sub/dir/t5.safetensors", True),
        ("custom_nodes", "x.safetensors", False),
        ("base_path", "x.safetensors", False),
        ("is_default", "x.safetensors", False),
        ("a/b", "x.safetensors", False),
        ("..", "x.safetensors", False),
        ("", "x.safetensors", False),
        ("vae", "../x.safetensors", False),
        ("vae", "a/../x.safetensors", False),
        ("vae", "/x.safetensors", False),
        ("vae", "a//x.safetensors", False),
        ("vae", "", False),
    ],
)
def test_only_a_plain_folder_and_a_name_inside_it_can_be_set_up(
    directory: str, name: str, valid: bool
) -> None:
    assert hf_models.valid_target(directory, name) is valid


def test_a_model_whose_folder_cannot_be_set_up_stays_attached(tmp_path: Path) -> None:
    path = tmp_path / "x.safetensors"
    path.write_bytes(b"01")
    entries, skipped = hf_models.plan_downloads(
        {"custom_nodes/x.safetensors": path},
        {"custom_nodes/x.safetensors": "custom_nodes"},
        {"custom_nodes/x.safetensors": "https://huggingface.co/o/r/resolve/main/x.safetensors"},
        "size",
        head=fake_head({"x.safetensors": remote(2)}),
    )
    assert entries == [] and list(skipped) == ["custom_nodes/x.safetensors"]


# --- the URLs on the workflow's nodes ---------------------------------------------------------


def test_model_urls_are_read_from_the_declared_models_of_every_node() -> None:
    nodes = [
        {"properties": {"models": [{"name": "ae.safetensors", "directory": "vae", "url": URL}]}},
        {"properties": {"models": [{"name": "x.sft", "directory": "loras"}]}},
        {"properties": {}},
        {"properties": {"models": "not a list"}},
        {"properties": {"models": [None, {"name": 1, "directory": "vae", "url": URL}]}},
        "not a node",
    ]
    assert hf_models.model_urls(nodes) == {"vae/ae.safetensors": URL}


def test_a_model_with_two_different_urls_is_not_downloaded() -> None:
    other = "https://huggingface.co/other/repo/resolve/main/ae.safetensors"
    nodes = [
        {"properties": {"models": [{"name": "ae.safetensors", "directory": "vae", "url": URL}]}},
        {"properties": {"models": [{"name": "ae.safetensors", "directory": "vae", "url": other}]}},
        {"properties": {"models": [{"name": "ae.safetensors", "directory": "vae", "url": URL}]}},
    ]
    assert hf_models.model_urls(nodes) == {}


# --- the job template ---------------------------------------------------------------------------


@pytest.fixture
def template() -> dict[str, Any]:
    return yaml.safe_load(submit.JOB_TEMPLATE.read_text(encoding="utf-8"))


ENTRY = {
    "directory": "vae",
    "name": "ae.safetensors",
    "repo": "a/b",
    "path": "ae.safetensors",
    "revision": COMMIT,
    "size": 10,
    "sha256": SHA,
}


def test_the_default_template_can_load_downloaded_models(template: dict[str, Any]) -> None:
    assert hf_models.supports_downloads(template)


def test_a_template_without_the_hook_keeps_attaching_its_models(template: dict[str, Any]) -> None:
    for environment in template["jobEnvironments"]:
        for file in environment["script"]["embeddedFiles"]:
            file["data"] = file["data"].replace(hf_models.HOOK_VARIABLE, "OTHER")
    before = copy.deepcopy(template)
    assert not hf_models.supports_downloads(template)
    assert not hf_models.apply_download_list(template, [ENTRY])
    assert template == before


def test_the_list_adds_one_environment_that_runs_before_comfyui(template: dict[str, Any]) -> None:
    names = [e["name"] for e in template["jobEnvironments"]]
    assert hf_models.apply_download_list(template, [ENTRY])
    assert [e["name"] for e in template["jobEnvironments"]] == [hf_models.ENVIRONMENT_NAME, *names]
    environment = template["jobEnvironments"][0]
    files = {f["name"]: f["data"] for f in environment["script"]["embeddedFiles"]}
    assert json.loads(files["Downloads"]) == [ENTRY]
    assert files["Download"] == hf_models.WORKER_SCRIPT.read_text(encoding="utf-8")


def test_applying_the_list_twice_replaces_the_environment(template: dict[str, Any]) -> None:
    assert hf_models.apply_download_list(template, [ENTRY])
    assert hf_models.apply_download_list(template, [{**ENTRY, "size": 11}])
    environments = [
        e for e in template["jobEnvironments"] if e["name"] == hf_models.ENVIRONMENT_NAME
    ]
    assert len(environments) == 1
    assert json.loads(environments[0]["script"]["embeddedFiles"][0]["data"])[0]["size"] == 11


def test_an_empty_list_changes_nothing(template: dict[str, Any]) -> None:
    before = copy.deepcopy(template)
    assert not hf_models.apply_download_list(template, [])
    assert template == before


def test_a_list_too_long_to_embed_leaves_the_models_attached(template: dict[str, Any]) -> None:
    before = copy.deepcopy(template)
    many = [
        {**ENTRY, "name": f"m{i}.safetensors", "path": f"p/{i}.safetensors"} for i in range(900)
    ]
    assert not hf_models.apply_download_list(template, many)
    assert template == before


def test_the_template_with_downloads_is_a_valid_job_template(template: dict[str, Any]) -> None:
    # The embedded script has no {{ }} that OpenJD would read as a format string.
    assert hf_models.apply_download_list(template, [ENTRY])
    decode_job_template(template=template, supported_extensions=["EXPR"])


def test_the_token_is_not_in_the_environment_the_job_gets(template: dict[str, Any]) -> None:
    """The secret's value is read on the worker. The job carries neither it nor its name."""
    assert hf_models.apply_download_list(template, [ENTRY])
    environment = template["jobEnvironments"][0]
    assert environment["variables"] == {"COMFYUI_SESSION_DIR": "{{Session.WorkingDirectory}}"}
    text = json.dumps(template)
    assert "HF_TOKEN" not in json.dumps(template["jobEnvironments"][0]["variables"])
    assert "openjd_env: HF" not in text and "openjd_env: COMFYUI_HF_TOKEN" not in text
    assert "parameterDefinitions" not in environment
    assert not any("oken" in str(p.get("name", "")) for p in template["parameterDefinitions"])


# --- the short-lived HEAD cache ----------------------------------------------------------------


def test_a_good_head_answer_is_kept_for_a_few_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    hf_models.clear_head_cache()
    calls: list[str] = []

    def head(ref: HFRef, token: str | None = None, **kwargs: Any) -> HFRemote | None:
        calls.append(ref.path)
        return remote(10)

    monkeypatch.setattr(hf_models, "head_remote", head)
    ref = HFRef("a/b", "main", "f.sft")
    assert hf_models.cached_head(ref) == remote(10)
    assert hf_models.cached_head(ref) == remote(10)
    assert calls == ["f.sft"]
    now = hf_models.time.monotonic()
    monkeypatch.setattr(hf_models.time, "monotonic", lambda: now + hf_models._HEAD_TTL_SECONDS + 1)
    hf_models.cached_head(ref)
    assert calls == ["f.sft", "f.sft"]
    hf_models.clear_head_cache()


def test_a_missing_answer_is_cached_briefly(monkeypatch: pytest.MonkeyPatch) -> None:
    hf_models.clear_head_cache()
    calls: list[str] = []

    def head(ref: HFRef, token: str | None = None, **kwargs: Any) -> HFRemote | None:
        assert kwargs["timeout"] == 3.0
        calls.append("x")
        return None

    monkeypatch.setattr(hf_models, "head_remote", head)
    ref = HFRef("a/b", "main", "f.sft")
    assert hf_models.cached_head(ref) is None and hf_models.cached_head(ref) is None
    assert len(calls) == 1
    now = hf_models.time.monotonic()
    monkeypatch.setattr(hf_models.time, "monotonic", lambda: now + 31)
    assert hf_models.cached_head(ref) is None
    assert len(calls) == 2


def test_the_cache_tells_a_request_with_a_token_from_one_without(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A gated file answers differently with and without a token, so the answers are kept apart.
    The key holds only whether there was a token, never its value."""
    hf_models.clear_head_cache()
    monkeypatch.setattr(
        hf_models, "head_remote", lambda ref, token=None, **k: remote(10) if token else None
    )
    ref = HFRef("a/b", "main", "f.sft")
    assert hf_models.cached_head(ref, None) is None
    assert hf_models.cached_head(ref, "hf_secret123") == remote(10)
    assert hf_models.cached_head(ref, None) is None
    assert not any("hf_secret123" in repr(key) for key in hf_models._head_answers)
    hf_models.clear_head_cache()


@pytest.mark.parametrize("enabled", [False, True])
def test_template_orders_attached_downloaded_and_studio_paths(tmp_path, enabled):
    """Run the actual Bash argument builder with and without the worker environment."""
    import os
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Requires Bash")
    template = yaml.safe_load(submit.JOB_TEMPLATE.read_text(encoding="utf-8"))
    server = next(env for env in template["jobEnvironments"] if env["name"] == "ComfyUIServer")
    script = next(
        f["data"] for f in server["script"]["embeddedFiles"] if "MODEL_PATH_FILES=()" in f["data"]
    )
    start = script.index("MODEL_PATH_FILES=()")
    end = script.index("\n\n", script.index("MODEL_PATH_ARGS=()", start))
    env = {
        **os.environ,
        "MODEL_PATHS": "attached.yaml",
        "COMFYUI_EXTRA_MODEL_PATHS_CONFIG": "studio.yaml",
    }
    env.pop("COMFYUI_HF_MODEL_PATHS", None)
    expected = ["attached.yaml"]
    if enabled:
        env["COMFYUI_HF_MODEL_PATHS"] = "worker paths.yaml"
        expected.append("worker paths.yaml")
    for path in expected:
        (tmp_path / path).write_text("{}", encoding="utf-8")
    expected.append("studio.yaml")
    command = "set -eu\n" + script[start:end] + '\nprintf "%s\\n" "${MODEL_PATH_ARGS[@]}"'
    result = subprocess.run(
        [bash, "-c", command], cwd=tmp_path, env=env, text=True, capture_output=True, check=True
    )
    assert result.stdout.splitlines() == [f"--extra-model-paths-config={path}" for path in expected]
