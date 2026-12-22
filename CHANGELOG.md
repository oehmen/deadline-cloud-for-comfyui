## 0.2.0 (2026-12-21)

### Features
* Workflows that build lists with the core Create List or Load Image (from Folder) nodes now run one Deadline Cloud task per item instead of one task for the whole workflow. Tasks run in parallel and retry on their own, and output files have the item in their names, the same as a local Run. You don't have to turn anything on. (#59)
* Added the Int Values, Float Values, Text Values and Combine Values nodes in the Deadline Cloud category. Use them to run a workflow across different seeds, settings or prompts, or every combination of them. Each value or combination runs as its own task, and output file names include the values (for example `ComfyUI_seed-1_cfg-5.0_00001_.png`). Workers don't need these nodes installed. (#63)
* When several lists feed a workflow without a Combine Values node, the panel and the quick submit popover now tell you that the lists are matched one to one. (#63)

### Bug Fixes
* Fixed queue lookups, queue parameters, storage profiles and job submission going to your AWS profile's region instead of the selected farm's region. Picking a farm in a different region now works. (#60)
## 0.1.2 (2026-12-14)

### Bug Fixes
* Fixed a bug where submitting a workflow that uses local models failed with "Hidden parameters \"ComfyModelRoot0\" ... are missing values" on Deadline Cloud 0.61.0. These submissions now pass validation and keep their mapped model paths. (#55)
* Unchanged models no longer get hashed again on every submission. Models are now attached at their original paths, so cached hashes are reused across submissions and when you switch workflows. This makes repeat submissions faster. (#53)
## 0.1.1 (2026-12-04)

### Features

* Initial AWS Deadline Cloud submitter for ComfyUI.
* Linux x86_64, Windows x64 and macOS Apple Silicon submitter installers.
