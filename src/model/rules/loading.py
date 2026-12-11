"""Reading a versioned rule file (002 contracts/rule-files.md): YAML in, a validated model out."""

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError

from config.settings import ConfigurationError

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class RuleFileError(ConfigurationError):
    """A rule file is missing, not YAML, or fails validation. The CLI exits 2 (worker-cli.md); the
    message names the file and each bad path."""


def load_rule_file[T: BaseModel](path: Path, model: type[T]) -> T:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RuleFileError(f"Rule file {path} cannot be read: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise RuleFileError(f"Rule file {path} is not valid YAML") from exc
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(part) for part in error['loc']) or '(root)'}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        ]
        raise RuleFileError(f"Rule file {path} is invalid: " + "; ".join(problems)) from exc
