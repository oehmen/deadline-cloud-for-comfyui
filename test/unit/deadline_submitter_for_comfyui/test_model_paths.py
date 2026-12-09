# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
import json

import pytest
import yaml
from openjd.model import decode_job_template

from deadline.comfyui_submitter.model_paths import MODEL_ROOTS_ENV, attach_model_paths
from deadline.comfyui_submitter.submit import JOB_TEMPLATE, create_job_bundle


def make_model(root, name):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic model")
    return path.resolve()


@pytest.mark.parametrize("extension", [".yaml", ".json"])
def test_maps_selected_original_files_from_multiple_model_roots(tmp_path, extension):
    template = tmp_path / ("template" + extension)
    document = yaml.safe_load(JOB_TEMPLATE.read_text())
    template.write_text(json.dumps(document) if extension == ".json" else yaml.safe_dump(document))
    checkpoint = make_model(tmp_path / "external models", "nested/checkpoint.safetensors")
    lora = make_model(tmp_path / "other drive", "lora.safetensors")
    unused = make_model(tmp_path / "external models", "unused.safetensors")
    models = {
        "checkpoints/nested/checkpoint.safetensors": checkpoint,
        "loras/lora.safetensors": lora,
    }
    directories = {key: key.split("/")[0] for key in models}

    result = attach_model_paths(models, directories, template)

    assert result is not None
    assert result.filenames == models
    assert unused not in result.filenames.values()
    assert result.values == {
        "ComfyModelRoot0": str((tmp_path / "external models").resolve()),
        "ComfyModelRoot1": str((tmp_path / "other drive").resolve()),
    }
    changed = yaml.safe_load(template.read_text())
    decode_job_template(template=changed, supported_extensions=["EXPR"])
    [environment] = changed["jobEnvironments"]
    assert json.loads(environment["variables"][MODEL_ROOTS_ENV]) == [
        ["checkpoints", "COMFYUI_MODEL_ROOT_0"],
        ["loras", "COMFYUI_MODEL_ROOT_1"],
    ]
    assert environment["variables"]["COMFYUI_MODEL_ROOT_0"] == "{{Param.ComfyModelRoot0}}"
    definitions = {p["name"]: p for p in changed["parameterDefinitions"]}
    assert definitions["ComfyModelRoot0"]["type"] == "PATH"
    assert definitions["ComfyModelRoot0"]["dataFlow"] == "NONE"
    assert definitions["ComfyModelRoot0"]["userInterface"] == {"control": "HIDDEN"}
    # Hidden parameters need a default: the Deadline Cloud library rejects the bundle otherwise.
    assert definitions["ComfyModelRoot0"]["default"] == ""


def test_two_model_roots_of_the_same_category_keep_separate_paths(tmp_path):
    template = tmp_path / "template.yaml"
    template.write_text(JOB_TEMPLATE.read_text())
    models = {
        "checkpoints/one.safetensors": make_model(tmp_path / "first", "one.safetensors"),
        "checkpoints/two.safetensors": make_model(tmp_path / "second", "two.safetensors"),
    }
    result = attach_model_paths(models, {key: "checkpoints" for key in models}, template)
    assert result is not None
    assert list(result.values.values()) == [
        str((tmp_path / "first").resolve()),
        str((tmp_path / "second").resolve()),
    ]


def test_switching_workflows_keeps_shared_model_attachment_paths(tmp_path):
    shared = make_model(tmp_path / "models", "shared.safetensors")
    only_a = make_model(tmp_path / "models", "only_a.safetensors")
    only_b = make_model(tmp_path / "models", "only_b.safetensors")
    bundles = []
    for files in ([shared, only_a], [shared, only_b], [shared, only_a]):
        bundle, _ = create_job_bundle(JOB_TEMPLATE, {}, "workflow", tmp_path / "bundles")
        bundles.append(bundle)
        models = {f"checkpoints/{path.name}": path for path in files}
        result = attach_model_paths(
            models, {key: "checkpoints" for key in models}, bundle / "template.yaml"
        )
        assert result is not None
        assert result.filenames["checkpoints/shared.safetensors"] == shared
        assert set(result.filenames.values()) == set(files)
        assert not (bundle / "local_models").exists()
    assert len(set(bundles)) == 3


@pytest.mark.parametrize(
    "reason", ["old_template", "collision", "parameter_limit", "env_collision"]
)
def test_unsupported_templates_fall_back_without_modification(tmp_path, reason):
    template = tmp_path / "template.yaml"
    document = yaml.safe_load(JOB_TEMPLATE.read_text())
    [environment] = document["jobEnvironments"]
    if reason == "old_template":
        environment["variables"].pop(MODEL_ROOTS_ENV)
    elif reason == "collision":
        document["parameterDefinitions"].append({"name": "ComfyModelRoot0", "type": "STRING"})
    elif reason == "env_collision":
        environment["variables"]["COMFYUI_MODEL_ROOT_0"] = "studio value"
    else:
        while len(document["parameterDefinitions"]) < 50:
            document["parameterDefinitions"].append(
                {"name": f"Studio{len(document['parameterDefinitions'])}", "type": "STRING"}
            )
    original = yaml.safe_dump(document)
    template.write_text(original)
    source = make_model(tmp_path / "models", "model.safetensors")
    assert (
        attach_model_paths(
            {"checkpoints/model.safetensors": source},
            {"checkpoints/model.safetensors": "checkpoints"},
            template,
        )
        is None
    )
    assert template.read_text() == original


@pytest.mark.parametrize("folder", ["custom_nodes", "base_path", "is_default", "../checkpoints"])
def test_refuses_reserved_or_unsafe_model_folders(tmp_path, folder):
    template = tmp_path / "template.yaml"
    template.write_text(JOB_TEMPLATE.read_text())
    source = make_model(tmp_path / "models", "model.safetensors")
    original = template.read_text()
    key = f"{folder}/model.safetensors"
    assert attach_model_paths({key: source}, {key: folder}, template) is None
    assert template.read_text() == original


@pytest.mark.parametrize(
    ("actual", "logical"),
    [
        ("different.safetensors", "logical.safetensors"),
        ("MODEL.safetensors", "model.safetensors"),
        ("Nested/model.safetensors", "nested/model.safetensors"),
    ],
)
def test_mismatched_model_name_falls_back_to_staging(tmp_path, actual, logical):
    template = tmp_path / "template.yaml"
    template.write_text(JOB_TEMPLATE.read_text())
    source = make_model(tmp_path / "models", actual)
    assert (
        attach_model_paths(
            {f"checkpoints/{logical}": source},
            {f"checkpoints/{logical}": "checkpoints"},
            template,
        )
        is None
    )


@pytest.mark.parametrize("name", ["../model.safetensors", "/model.safetensors"])
def test_unsafe_model_names_do_not_modify_the_template(tmp_path, name):
    template = tmp_path / "template.yaml"
    template.write_text(JOB_TEMPLATE.read_text())
    original = template.read_text()
    source = make_model(tmp_path / "models", "model.safetensors")
    key = f"checkpoints/{name}"
    assert attach_model_paths({key: source}, {key: "checkpoints"}, template) is None
    assert template.read_text() == original


def test_missing_model_falls_back_without_modifying_the_template(tmp_path):
    template = tmp_path / "template.yaml"
    template.write_text(JOB_TEMPLATE.read_text())
    original = template.read_text()
    key = "checkpoints/missing.safetensors"
    assert (
        attach_model_paths({key: tmp_path / "missing.safetensors"}, {key: "checkpoints"}, template)
        is None
    )
    assert template.read_text() == original
