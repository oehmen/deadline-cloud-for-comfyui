# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.

import re
from pathlib import Path

# For distributed open source and proprietary code, we must include a copyright header in source every file:
_copyright_header_re = re.compile(
    r"Copyright Amazon\.com, Inc\. or its affiliates\. All Rights Reserved\.", re.IGNORECASE
)


class FileMissingCopyRight(Exception):
    filepath: Path

    def __init__(self, message, filepath):
        super().__init__(message)
        self.filepath = filepath


def _check_file(filename: Path) -> None:
    # Python source is UTF-8, whatever the platform's default encoding is.
    with open(filename, encoding="utf-8") as infile:
        for lines_read, line in enumerate(infile, start=1):
            if _copyright_header_re.search(line):
                return  # success
            if lines_read > 10:
                raise FileMissingCopyRight(
                    f"Could not find a valid Amazon.com copyright header in the top of {filename}."
                    " Please add one.",
                    Path(filename),
                )
        # __init__.py files are usually empty, this is to catch that.
        raise FileMissingCopyRight(
            f"Could not find a valid Amazon.com copyright header in the top of {filename}."
            " Please add one.",
            Path(filename),
        )


def _is_version_file(filename: Path) -> bool:
    return filename.name == "_version.py"


def test_copyright_headers():
    """Verifies every file has an Amazon copyright header."""
    root_project_dir = Path(__file__)
    # The root of the project is the directory that contains the test directory.
    while not (root_project_dir / "test").exists():
        root_project_dir = root_project_dir.parent
    # Call out every directory & extension we expect to see copyright headers in; non-exhaustive but best-effort
    top_level_dirs = [
        "src",
        "test",
        "scripts",
        "frontend",
        "installer",
        "install_builder",
        "pipeline",
    ]
    file_count = 0
    failed_files = set()
    for top_level_dir in top_level_dirs:
        for glob_pattern in (
            "**/*.py",
            "**/*.sh",
            "**/Dockerfile",
            "**/*.ts",
            "**/*.js",
            "**/*.mjs",
            "**/*.ps1",
            "**/*.xml",
        ):
            for path in Path(root_project_dir / top_level_dir).glob(glob_pattern):
                # npm's packages, such as TypeScript, aren't this project's code.
                if "node_modules" in path.parts:
                    continue
                print(path)
                if not _is_version_file(path):
                    try:
                        _check_file(path)
                    except FileMissingCopyRight as e:
                        failed_files.add(e.filepath)
                file_count += 1

    # The installer and the extension's entry point sit at the root.
    for path in root_project_dir.glob("*.py"):
        print(path)
        try:
            _check_file(path)
        except FileMissingCopyRight as e:
            failed_files.add(e.filepath)
        file_count += 1

    if failed_files:
        formatted_failed_files = "\n\t".join(str(filepath) for filepath in failed_files)
        raise AssertionError(
            f"Found {len(failed_files)} files without copyright headers:\n\t{formatted_failed_files}"
        )

    print(f"test_copyright_headers checked {file_count} files successfully.")


if __name__ == "__main__":
    test_copyright_headers()
