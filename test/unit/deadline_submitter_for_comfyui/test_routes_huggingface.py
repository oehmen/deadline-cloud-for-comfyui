# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# ruff: noqa: F401, F811
"""
What the job bundle holds for a local model that is public on Hugging Face: no attachment, and
a download list in the job template that pins the commit. Builds the bundle the way the panel's
routes do, with ComfyUI's `server` and `folder_paths` replaced by stand-ins.
"""

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml

from deadline.comfyui_submitter import hf_models, submit
from deadline.comfyui_submitter.hf_models import HFRef, HFRemote

from .test_routes import _impact_folders, _list_workflow, comfy

COMMIT = "d31e04067066d92c55ece2b01748dcc337725d7a"
SHA = "ead426278b49030e9da5df862994f25ce94ab2ee4df38b556ddddb3db093bf72"
VAE_URL = "https://huggingface.co/stabilityai/sd-vae-ft-mse-original/resolve/main/vae.safetensors"
CKPT_URL = "https://huggingface.co/Comfy-Org/sd15/resolve/main/sd15.safetensors"

WORKFLOW = {
    "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd15.safetensors"}},
    "2": {"class_type": "VAELoader", "inputs": {"vae_name": "vae.safetensors"}},
    "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "style.safetensors"}},
    "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}},
}
UI_WORKFLOW = {
    "nodes": [
        {
            "id": 1,
            "type": "CheckpointLoaderSimple",
            "properties": {
                "models": [
                    {"name": "sd15.safetensors", "directory": "checkpoints", "url": CKPT_URL}
                ]
            },
        },
        {
            "id": 2,
            "type": "VAELoader",
            "properties": {
                "models": [{"name": "vae.safetensors", "directory": "vae", "url": VAE_URL}]
            },
        },
        # A model with a URL on another host, and one with none.
        {
            "id": 3,
            "type": "LoraLoader",
            "properties": {
                "models": [
                    {
                        "name": "style.safetensors",
                        "directory": "loras",
                        "url": "https://civitai.com/api/download/models/1",
                    }
                ]
            },
        },
    ]
}


@pytest.fixture(autouse=True)
def no_match_override(monkeypatch) -> None:
    monkeypatch.delenv(hf_models.MATCH_ENV_VAR, raising=False)
    monkeypatch.delenv(hf_models.GATED_ENV_VAR, raising=False)


@pytest.fixture
def models(comfy) -> dict[str, Path]:
    folder = comfy.tmp_path / "models"
    files = {}
    for directory, name, data in (
        ("checkpoints", "sd15.safetensors", b"c" * 100),
        ("vae", "vae.safetensors", b"v" * 40),
        ("loras", "style.safetensors", b"l" * 10),
    ):
        path = folder / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        files[directory] = path
    return files


class Head:
    """Stands in for the HEAD request: answers by file path, and remembers the token it got."""

    def __init__(self, answers: dict[str, HFRemote | None]):
        self.answers = answers
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, ref: HFRef, token: str | None = None, **kwargs: Any) -> HFRemote | None:
        self.calls.append((ref.path, token))
        return self.answers.get(ref.path)


GOOD: dict[str, HFRemote | None] = {
    "sd15.safetensors": HFRemote(100, SHA, COMMIT),
    "vae.safetensors": HFRemote(40, "b" * 64, "a" * 40),
}


def build(
    comfy,
    monkeypatch,
    head: Head,
    template: Path | None = None,
    config: dict[str, Any] | None = None,
    token: str | None = None,
    **body: Any,
):
    monkeypatch.setattr(hf_models, "head_remote", head)
    monkeypatch.setattr(hf_models, "hf_token", lambda: token)
    request = {"workflow": WORKFLOW, "ui_workflow": UI_WORKFLOW, "name": "hf", **body}
    return asyncio.run(
        comfy.routes._build_bundle(
            request,
            WORKFLOW,
            template or submit.JOB_TEMPLATE,
            ({"huggingface_match": "size"} if config is None else config),
            submission=False,
        )
    )


def read_template(bundle: Any) -> dict[str, Any]:
    return yaml.safe_load((bundle.bundle_dir / "template.yaml").read_text(encoding="utf-8"))


def downloads(bundle: Any) -> list[dict[str, Any]]:
    template = read_template(bundle)
    environments = [e for e in template["jobEnvironments"] if e["name"] == "HuggingFaceModels"]
    if not environments:
        return []
    files = {f["name"]: f["data"] for f in environments[0]["script"]["embeddedFiles"]}
    return json.loads(files["Downloads"])


def attached(bundle: Any) -> list[str]:
    references = yaml.safe_load((bundle.bundle_dir / "asset_references.yaml").read_text())
    return references["assetReferences"]["inputs"]["filenames"]


def test_models_that_match_are_listed_and_not_attached(comfy, monkeypatch, models) -> None:
    head = Head(GOOD)
    bundle = build(comfy, monkeypatch, head)
    assert downloads(bundle) == [
        {
            "directory": "checkpoints",
            "name": "sd15.safetensors",
            "repo": "Comfy-Org/sd15",
            "path": "sd15.safetensors",
            "revision": COMMIT,
            "size": 100,
            "sha256": SHA,
        },
        {
            "directory": "vae",
            "name": "vae.safetensors",
            "repo": "stabilityai/sd-vae-ft-mse-original",
            "path": "vae.safetensors",
            "revision": "a" * 40,
            "size": 40,
            "sha256": "b" * 64,
        },
    ]
    # Only the model without a Hugging Face URL goes up with the job.
    assert attached(bundle) == [str(models["loras"])]
    assert str(models["checkpoints"]) not in json.dumps(bundle.values)
    assert str(models["vae"]) not in json.dumps(bundle.values)
    assert bundle.values["ComfyModelRoot0"] == str(models["loras"].parent)
    assert "ComfyModelRoot1" not in bundle.values
    assert bundle.warnings == []
    # The civitai URL isn't asked about.
    assert sorted(path for path, _ in head.calls) == ["sd15.safetensors", "vae.safetensors"]


def test_the_job_still_validates_with_the_download_environment(comfy, monkeypatch, models) -> None:
    from openjd.model import decode_job_template

    bundle = build(comfy, monkeypatch, Head(GOOD))
    template = read_template(bundle)
    decode_job_template(template=template, supported_extensions=["EXPR"])
    assert [e["name"] for e in template["jobEnvironments"]][:2] == [
        "HuggingFaceModels",
        "ComfyUIServer",
    ]


def test_a_model_of_another_size_is_attached(comfy, monkeypatch, models) -> None:
    head = Head({**GOOD, "vae.safetensors": HFRemote(41, "b" * 64, "a" * 40)})
    bundle = build(comfy, monkeypatch, head)
    assert [e["name"] for e in downloads(bundle)] == ["sd15.safetensors"]
    assert str(models["vae"]) in attached(bundle)


def test_models_are_attached_when_huggingface_does_not_answer(comfy, monkeypatch, models) -> None:
    bundle = build(comfy, monkeypatch, Head({}))
    assert downloads(bundle) == []
    assert [e["name"] for e in read_template(bundle)["jobEnvironments"]] == ["ComfyUIServer"]
    assert sorted(attached(bundle)) == sorted(str(p) for p in models.values())


@pytest.mark.parametrize("how", ["config", "environment", "default"])
def test_mode_off_attaches_everything_without_asking(comfy, monkeypatch, models, how) -> None:
    head = Head(GOOD)
    config = {"huggingface_match": "off"} if how == "config" else {}
    if how == "environment":
        monkeypatch.setenv(hf_models.MATCH_ENV_VAR, "off")
    bundle = build(comfy, monkeypatch, head, config=config)
    assert downloads(bundle) == []
    assert head.calls == []
    assert sorted(attached(bundle)) == sorted(str(p) for p in models.values())


def test_a_template_without_the_hook_attaches_its_models(comfy, monkeypatch, models) -> None:
    document = yaml.safe_load(submit.JOB_TEMPLATE.read_text(encoding="utf-8"))
    for environment in document["jobEnvironments"]:
        for file in environment["script"]["embeddedFiles"]:
            file["data"] = file["data"].replace(hf_models.HOOK_VARIABLE, "OTHER")
    studio = comfy.tmp_path / "studio.yaml"
    studio.write_text(yaml.safe_dump(document), encoding="utf-8")
    head = Head(GOOD)
    bundle = build(comfy, monkeypatch, head, template=studio)
    assert downloads(bundle) == []
    assert head.calls == []
    assert sorted(attached(bundle)) == sorted(str(p) for p in models.values())


def test_removal_precedes_matching_even_for_a_stale_plan(comfy, monkeypatch, models) -> None:
    head = Head(GOOD)
    bundle = build(comfy, monkeypatch, head, excludedModels=["vae/vae.safetensors"])
    assert [e["name"] for e in downloads(bundle)] == ["sd15.safetensors"]
    assert head.calls == [("sd15.safetensors", None)]
    assert str(models["vae"]) not in attached(bundle)
    assert any("vae.safetensors won't be attached" in w for w in bundle.warnings)


def test_plan_explains_skips_and_bundle_warns_on_fallback(comfy, monkeypatch, models) -> None:
    result = plan(comfy, monkeypatch, Head({}))
    assert any("vae/vae.safetensors" in w and "Hugging Face" in w for w in result["warnings"])
    bundle = build(comfy, monkeypatch, Head({}), plannedDownloads=["vae/vae.safetensors"])
    assert str(models["vae"]) in attached(bundle)
    assert any("vae/vae.safetensors" in w and "upload" in w for w in bundle.warnings)


def test_a_removed_attached_model_is_still_left_out(comfy, monkeypatch, models) -> None:
    bundle = build(comfy, monkeypatch, Head(GOOD), excludedModels=["loras/style.safetensors"])
    assert [e["name"] for e in downloads(bundle)] == ["sd15.safetensors", "vae.safetensors"]
    assert str(models["loras"]) not in attached(bundle)
    assert any("style.safetensors won't be attached" in w for w in bundle.warnings)


def test_the_workstations_token_asks_huggingface_but_never_reaches_the_bundle(
    comfy, monkeypatch, models
) -> None:
    token = "hf_workstationTokenValue1234567890"

    class GatedHead(Head):
        def __call__(self, ref: HFRef, token: str | None = None, **kwargs: Any) -> HFRemote | None:
            response = super().__call__(ref, token)
            return None if ref.path == "vae.safetensors" and not token else response

    head = GatedHead(GOOD)
    result = plan(comfy, monkeypatch, head, token=token)
    assert [m["name"] for m in result["downloadedModels"]] == ["sd15.safetensors"]
    assert all(tok is None for _, tok in head.calls)
    head.calls.clear()
    monkeypatch.setenv(hf_models.GATED_ENV_VAR, "1")
    bundle = build(comfy, monkeypatch, head, token=token)
    assert head.calls == [
        ("sd15.safetensors", None),
        ("vae.safetensors", None),
        ("vae.safetensors", token),
    ]
    assert downloads(bundle)
    for path in bundle.bundle_dir.rglob("*"):
        if path.is_file():
            assert token not in path.read_text(encoding="utf-8", errors="ignore"), path.name
    assert token not in json.dumps(bundle.values)


# --- the panel's plan ---------------------------------------------------------------------------


def plan(
    comfy, monkeypatch, head: Head, config: dict[str, Any] | None = None, token: str | None = None
):
    monkeypatch.setattr(hf_models, "head_remote", head)
    monkeypatch.setattr(hf_models, "hf_token", lambda: token)
    hf_models.clear_head_cache()
    monkeypatch.setattr(
        comfy.routes,
        "load_config",
        lambda: ({"huggingface_match": "size"} if config is None else config),
    )
    body = {"workflow": WORKFLOW, "ui_workflow": UI_WORKFLOW, "name": "hf"}
    return comfy.routes._plan(body, WORKFLOW, submit.JOB_TEMPLATE)


def test_the_plan_lists_downloaded_models_apart_from_attached_ones(
    comfy, monkeypatch, models
) -> None:
    result = plan(comfy, monkeypatch, Head(GOOD))
    assert [m["id"] for m in result["downloadedModels"]] == [
        "checkpoints/sd15.safetensors",
        "vae/vae.safetensors",
    ]
    assert result["downloadedModels"][0] == {
        "id": "checkpoints/sd15.safetensors",
        "name": "sd15.safetensors",
        "directory": "checkpoints",
        "path": str(models["checkpoints"]),
        "size": 100,
        "repo": "Comfy-Org/sd15",
    }
    # Only the model without a Hugging Face URL is attached.
    assert [m["id"] for m in result["localModels"]] == ["loras/style.safetensors"]
    assert result["warnings"] == []


def test_the_plan_matches_what_the_bundle_does(comfy, monkeypatch, models) -> None:
    head = Head({**GOOD, "vae.safetensors": HFRemote(41, "b" * 64, "a" * 40)})
    result = plan(comfy, monkeypatch, head)
    bundle = build(comfy, monkeypatch, head)
    planned = {m["id"] for m in result["downloadedModels"]}
    assert planned == {f"{e['directory']}/{e['name']}" for e in downloads(bundle)}
    assert {m["id"] for m in result["localModels"]} == {
        "vae/vae.safetensors",
        "loras/style.safetensors",
    }


@pytest.mark.parametrize("config", [{"huggingface_match": "off"}])
def test_the_plan_with_the_setting_off_attaches_everything(
    comfy, monkeypatch, models, config
) -> None:
    head = Head(GOOD)
    result = plan(comfy, monkeypatch, head, config)
    assert result["downloadedModels"] == []
    assert len(result["localModels"]) == 3
    assert head.calls == []


def test_the_plan_attaches_models_when_huggingface_cannot_be_asked(
    comfy, monkeypatch, models
) -> None:
    result = plan(comfy, monkeypatch, Head({}))
    assert result["downloadedModels"] == []
    assert len(result["localModels"]) == 3


def test_a_failing_check_does_not_break_the_plan(comfy, monkeypatch, models) -> None:
    def broken(ref: HFRef, token: str | None = None, **kwargs: Any) -> HFRemote | None:
        raise RuntimeError("boom")

    result = plan(comfy, monkeypatch, broken)  # type: ignore[arg-type]
    assert result["downloadedModels"] == []
    assert len(result["localModels"]) == 3


def test_the_plan_asks_huggingface_once_for_repeated_plans(comfy, monkeypatch, models) -> None:
    head = Head(GOOD)
    plan(comfy, monkeypatch, head)
    first = len(head.calls)
    # The panel asks again when a setting changes. The answers are kept, so no new requests.
    comfy.routes._plan(
        {"workflow": WORKFLOW, "ui_workflow": UI_WORKFLOW, "name": "hf"},
        WORKFLOW,
        submit.JOB_TEMPLATE,
    )
    assert first == 2 and len(head.calls) == first


def test_the_plan_does_not_write_a_bundle_or_change_the_models(comfy, monkeypatch, models) -> None:
    plan(comfy, monkeypatch, Head(GOOD))
    assert not (comfy.tmp_path / "user" / "deadline_submissions").exists()
    assert all(path.exists() for path in models.values())


@pytest.mark.parametrize("mode", ["off", "size"])
def test_task_edit_precedes_matching_and_only_matching_leaves_the_loop(
    comfy, models, monkeypatch, mode
):
    workflow = _list_workflow()
    workflow["4"]["inputs"]["ckpt_name"] = "sd15.safetensors"
    body = {"workflow": workflow, "ui_workflow": UI_WORKFLOW}
    loop_thread = threading.get_ident()
    original = comfy.routes.create_job_bundle
    hf_edit = comfy.routes._edit_hf_template

    def create(*args, **kwargs):
        assert (threading.get_ident() == loop_thread) == (mode == "off")
        return original(*args, **kwargs)

    def check_tasks(document, *args):
        assert "parameterSpace" in document["steps"][0]
        return hf_edit(document, *args)

    monkeypatch.setattr(comfy.routes, "create_job_bundle", create)
    monkeypatch.setattr(comfy.routes, "_edit_hf_template", check_tasks)
    monkeypatch.setattr(hf_models, "head_remote", Head(GOOD))
    bundle = asyncio.run(
        comfy.routes._build_bundle(
            body, workflow, submit.JOB_TEMPLATE, {"huggingface_match": mode}, submission=False
        )
    )
    assert "parameterSpace" in read_template(bundle)["steps"][0]
    assert bool(downloads(bundle)) == (mode == "size")


# --- with the upstream changes that merge around the downloads ----------------------------------

YOLO_URL = "https://huggingface.co/Bingsu/adetailer/resolve/main/face_yolov8m.pt"


def _build_workflow(comfy, monkeypatch, workflow, ui_workflow, head: Head):
    monkeypatch.setattr(hf_models, "head_remote", head)
    monkeypatch.setattr(hf_models, "hf_token", lambda: None)
    body = {"workflow": workflow, "ui_workflow": ui_workflow, "name": "hf"}
    return asyncio.run(
        comfy.routes._build_bundle(
            body, workflow, submit.JOB_TEMPLATE, {"huggingface_match": "size"}, submission=False
        )
    )


@pytest.mark.parametrize(
    "name, downloaded",
    [("bbox/face_yolov8m.pt", False), ("face_yolov8m.pt", True)],
    ids=["in-a-subfolder-type", "at-the-root"],
)
def test_a_model_that_a_subfolder_type_lists_stays_attached(
    comfy, monkeypatch, name, downloaded
) -> None:
    """
    Impact Subpack lists bbox/face_yolov8m.pt from ultralytics_bbox, a folder inside ultralytics.
    Attached, its root maps ultralytics_bbox on the worker too. Downloaded, it would only be in
    ultralytics there, and the node would have no options.
    """
    root = _impact_folders(comfy)
    model = root / name
    model.parent.mkdir(parents=True, exist_ok=True)
    (root / "bbox").mkdir(exist_ok=True)
    (root / "segm").mkdir(exist_ok=True)
    model.write_bytes(b"y" * 30)
    workflow = {
        "4": {"class_type": "UltralyticsDetectorProvider", "inputs": {"model_name": name}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}},
    }
    ui_workflow = {
        "nodes": [
            {
                "id": 4,
                "type": "UltralyticsDetectorProvider",
                "properties": {
                    "models": [{"name": name, "directory": "ultralytics", "url": YOLO_URL}]
                },
            }
        ]
    }
    head = Head({"face_yolov8m.pt": HFRemote(30, None, COMMIT)})
    bundle = _build_workflow(comfy, monkeypatch, workflow, ui_workflow, head)
    assert [e["name"] for e in downloads(bundle)] == ([name] if downloaded else [])
    if downloaded:
        assert attached(bundle) == []
        return
    assert attached(bundle) == [str(model.resolve())]
    # The root maps ultralytics_bbox to its bbox folder on the worker, as upstream does.
    [environment] = read_template(bundle)["jobEnvironments"]
    variables = environment["variables"]
    mapped = {
        folder: variables[variable]
        for folder, variable in json.loads(variables["COMFYUI_MODEL_ROOTS"])
    }
    assert mapped["ultralytics"] == "{{Param.ComfyModelRoot0}}"
    assert mapped["ultralytics_bbox"] == "{{Param.ComfyModelRoot0}}/bbox"
    assert bundle.values["ComfyModelRoot0"] == str(root.resolve())
    # Nothing is asked of Hugging Face for it, and the plan says why it's attached.
    assert head.calls == []
    monkeypatch.setattr(comfy.routes, "load_config", lambda: {"huggingface_match": "size"})
    hf_models.clear_head_cache()
    body = {"workflow": workflow, "ui_workflow": ui_workflow, "name": "hf"}
    result = comfy.routes._plan(body, workflow, submit.JOB_TEMPLATE)
    assert result["downloadedModels"] == []
    assert f"Attaching ultralytics/{name}: the worker also loads it through ultralytics_bbox." in (
        result["warnings"]
    )


def test_a_windows_model_name_is_downloaded_under_the_name_the_bundle_uses(
    comfy, monkeypatch, models
) -> None:
    """
    On Windows the bundle's workflow names a model in a subfolder with /, and the download links
    the file under that name, so the worker lists the name that the workflow asks for.
    """
    monkeypatch.setattr(
        comfy.routes,
        "with_forward_slash_model_names",
        lambda workflow: submit.with_forward_slash_model_names(workflow, "win32"),
    )
    model = models["checkpoints"].parent / "SD1.5" / "3d" / "toon.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"c" * 100)
    windows_name = "SD1.5\\3d\\toon.safetensors"
    workflow = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": windows_name}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}},
    }
    ui_workflow = {
        "nodes": [
            {
                "id": 1,
                "type": "CheckpointLoaderSimple",
                "properties": {
                    "models": [{"name": windows_name, "directory": "checkpoints", "url": CKPT_URL}]
                },
            }
        ]
    }
    bundle = _build_workflow(comfy, monkeypatch, workflow, ui_workflow, Head(GOOD))
    written = json.loads(bundle.workflow_path.read_text(encoding="utf-8"))
    assert written["1"]["inputs"]["ckpt_name"] == "SD1.5/3d/toon.safetensors"
    assert [(e["directory"], e["name"]) for e in downloads(bundle)] == [
        ("checkpoints", "SD1.5/3d/toon.safetensors")
    ]
    assert attached(bundle) == []
    assert not any("toon.safetensors" in warning for warning in bundle.warnings)
