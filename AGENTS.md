# Agent guide

This repository contains an AWS Deadline Cloud integration with ComfyUI: the
submitter extension under `src/` and its policies and automation.

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) before
preparing changes. Use conventional commit messages and PR titles, and sign
off commits for DCO.

Keep changes focused and inspect the staged file list before committing.
Local experiments and generated files may be present outside the tracked
integration.

Start each source file with
`# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.`; a unit
test enforces this. ComfyUI is licensed under the GPL-3.0 and is an external
dependency: do not bundle, vendor, or redistribute ComfyUI. Do not add model
weights, sample images, or other third-party assets to the repository.
Reference workflows may name the models they need; users supply those files.

Exception on the ODS fork (`oehmen/deadline-cloud-for-comfyui`): the job may
download a model on the worker from Hugging Face instead of uploading it as a
job attachment (`hf_models.py` on the submitter, `hf_download.py` on the
worker). Upstream rejects model-download code (aws-deadline PR #9). ODS keeps it
on the fork because uploading tens of gigabytes of public models with every
submission costs time and storage that a download on the worker does not. Keep
the exception narrow:

- Only a model that has a `https://huggingface.co/<owner>/<repo>/resolve/...`
  URL on its workflow node and matches the local file qualifies. No other host,
  and no model without a match.
- The job pins the commit and lists the files. The worker checks the size and
  the SHA-256 when it knows it.
- The token is only read on the worker from AWS Secrets Manager with the queue
  role. Never put it in a job parameter, in `openjd_env`, on a command line or
  in a log.
- Get maintainer approval before proposing this change upstream.

Declare GitHub Actions permissions explicitly. Third-party actions use full
commit SHA pins. Shared AWS Deadline Cloud workflows use
organization-maintained references.

The panel's source is the TypeScript in `frontend/`. `npm run build` compiles
it into `src/deadline/comfyui_submitter/web/`. Don't edit or commit the
compiled JavaScript.

Validate edited YAML and JSON. Use actionlint and the shared zizmor policy for
workflow changes.

The Python project uses Hatch. Run `hatch run lint` and `hatch run test`
before submitting changes. The shared workflow runs `hatch -v run lint`,
`hatch -v build`, and `hatch run test` across Linux, Windows, and macOS with
Python 3.13 and 3.14. The frontend CI job builds the TypeScript and runs the
compiled panel tests. CodeQL analyzes the Python source under `src/` and the
TypeScript source under `frontend/`.

Product CI requires a root `pyproject.toml` with `project.name` and
`build-system.build-backend`, Python source under `src/`, tests under `test/`
named `test_*.py` or `*_test.py`, and the Hatch default environment's `lint`
and `test` scripts in `hatch.toml`. Incomplete configuration fails the CI
readiness check.

Before merging product source, make the `Python CI` check from GitHub Actions
a required merge check.
