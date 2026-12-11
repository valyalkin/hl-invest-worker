"""A rule file's content cannot change without a version bump (rule-files.md, Constitution II).

`rules/VERSIONS.lock` holds one line per file: `<file> <version> <sha256>`. Editing a rule file
changes its hash; this test then fails until the file's `version` is bumped and the lock line is
updated to the new version and hash, so every stored result names the exact rules behind it.
"""

import hashlib
import re

import pytest
import yaml

from config.edgar import PROJECT_ROOT

RULES = PROJECT_ROOT / "rules"
LINE = re.compile(r"^(?P<file>\S+\.yaml) (?P<version>\d+\.\d+\.\d+) (?P<sha>[0-9a-f]{64})$")


def lock_entries() -> dict[str, tuple[str, str]]:
    entries: dict[str, tuple[str, str]] = {}
    for line in (RULES / "VERSIONS.lock").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = LINE.match(line)
        assert match, f"Malformed VERSIONS.lock line: {line!r}"
        entries[match["file"]] = (match["version"], match["sha"])
    return entries


def test_every_rule_file_is_locked() -> None:
    assert set(lock_entries()) == {path.name for path in RULES.glob("*.yaml")}


@pytest.mark.parametrize("name", sorted(path.name for path in RULES.glob("*.yaml")))
def test_content_changes_come_with_a_version_bump(name: str) -> None:
    path = RULES / name
    locked_version, locked_sha = lock_entries()[name]
    version = str(yaml.safe_load(path.read_text(encoding="utf-8"))["version"])
    sha = hashlib.sha256(path.read_bytes()).hexdigest()

    if sha != locked_sha:
        assert version != locked_version, (
            f"{name} changed but its version is still {version}: bump `version` in the file, then "
            f"update rules/VERSIONS.lock to `{name} <new version> {sha}`"
        )
        pytest.fail(
            f"{name} is now version {version}: "
            f"update rules/VERSIONS.lock to `{name} {version} {sha}`"
        )
    assert version == locked_version, (
        f"{name} says {version} but VERSIONS.lock says {locked_version}"
    )
