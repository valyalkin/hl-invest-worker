"""The container image must carry every file the jobs read at runtime.

The 002 release shipped an image without rules/ (the build context allow-list left it out), and
the first live universe-refresh failed with "Rule file /app/rules/universe-rules.yaml cannot be
read". These checks keep the allow-list and the Dockerfile in step with RULES_DIR's default.
"""

from pathlib import Path

from config.edgar import PROJECT_ROOT, EdgarSettings

DOCKERIGNORE = PROJECT_ROOT / ".dockerignore"
DOCKERFILE = PROJECT_ROOT / "Dockerfile"


def _default_rules_dir() -> Path:
    field = EdgarSettings.model_fields["rules_dir"]
    default = field.default
    assert isinstance(default, Path)
    return default


def test_rules_dir_default_is_inside_the_project() -> None:
    assert _default_rules_dir() == PROJECT_ROOT / "rules"


def test_build_context_allows_the_rule_files() -> None:
    lines = DOCKERIGNORE.read_text().splitlines()

    assert "!rules/" in lines


def test_image_copies_the_rule_files_next_to_src() -> None:
    lines = [line.strip() for line in DOCKERFILE.read_text().splitlines()]

    assert "COPY src ./src" in lines
    assert "COPY rules ./rules" in lines
