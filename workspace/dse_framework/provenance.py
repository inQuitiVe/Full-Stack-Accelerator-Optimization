"""
provenance.py — what a result record must say about where it came from.

A number without the commit, the training settings and the seed that produced it
cannot be reproduced; the March 2026 records carry none of them. Every record the
experiment scripts write gets:

    schema_version       3 (2: other field names; records without it predate the checks)
    repo_git_commit      commit of this repository, `repo_git_dirty` if files differ
    flow_code_sha256     one hash over the client-side flow code (works without git)
    hdnn_pim_opt_commit  commit of the software-model submodule
    seed                 the random seed
    training_config      the full data / training / hardware settings
    created_at_utc       when the run started
    server               what the EDA server reports for the job: hashes of the
                         generated header and TCL, RTL identity, tool versions,
                         synthesis-log error counts, timestamps

No heavy imports here: the tests load this module without PyTorch.
"""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

SCHEMA_VERSION = 3

_WORKSPACE = Path(__file__).resolve().parents[1]


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _git(directory: Path, *args: str) -> Optional[str]:
    try:
        result = subprocess.run(["git", "-C", str(directory)] + list(args), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_state(directory: Path) -> Dict[str, Any]:
    """Commit of the checkout at `directory`.

    Without git (the Docker container mounts only workspace/) the commit is taken
    from the environment variable FSO_GIT_COMMIT, and the record says so. With
    neither, the commit is None and `repo_git_reason` says why: it is never guessed.
    """
    commit = _git(directory, "rev-parse", "HEAD") if Path(directory).is_dir() else None
    if commit:
        status = _git(directory, "status", "--porcelain")
        return {"repo_git_commit": commit, "repo_git_dirty": bool(status), "repo_git_commit_source": "git"}
    from_env = os.environ.get("FSO_GIT_COMMIT", "").strip()
    if from_env:
        return {"repo_git_commit": from_env, "repo_git_dirty": None,
                "repo_git_commit_source": "environment variable FSO_GIT_COMMIT"}
    return {"repo_git_commit": None, "repo_git_dirty": None,
            "repo_git_reason": "no git checkout at the run location and FSO_GIT_COMMIT is not set"}


def submodule_commit(directory: Path) -> Optional[str]:
    """HEAD of a submodule checkout; None if `directory` is not its own repository."""
    if not Path(directory).is_dir():
        return None
    top = _git(directory, "rev-parse", "--show-toplevel")
    if not top or Path(top).resolve() != Path(directory).resolve():
        return None
    return _git(directory, "rev-parse", "HEAD")


def flow_code_sha256(workspace: Path = _WORKSPACE) -> str:
    """One SHA-256 over the client-side flow code: dse_framework/, the run scripts and the experiment list."""
    files = [path for pattern in ("dse_framework/**/*.py", "run_*.py", "experiments.py")
             for path in sorted(Path(workspace).glob(pattern))]
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(workspace).as_posix().encode("utf-8") + b"\t")
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()


def _package_version(name: str) -> Optional[str]:
    try:
        from importlib import metadata
        return metadata.version(name)
    except Exception:
        return None


def run_provenance(repo_root: Path, config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Provenance shared by all records of one run.

    Args:
        repo_root: the repository checkout (parent of workspace/).
        config:    {"seed": ..., "data": {...}, "training": {...}, "hardware": {...}},
                   the settings the evaluators were actually called with.
    """
    info: Dict[str, Any] = {"schema_version": SCHEMA_VERSION, "created_at_utc": utc_now()}
    info.update(git_state(Path(repo_root)))
    info["flow_code_sha256"] = flow_code_sha256()
    info["hdnn_pim_opt_commit"] = submodule_commit(_WORKSPACE / "HDnn-PIM-Opt")
    info["seed"] = config.get("seed")
    info["training_config"] = {key: config.get(key) for key in ("data", "training", "hardware")}
    info["client_versions"] = {
        "python": platform.python_version(),
        "torch": _package_version("torch"),
        "ax-platform": _package_version("ax-platform"),
        "botorch": _package_version("botorch"),
    }
    return info


def record_provenance(run: Dict[str, Any]) -> Dict[str, Any]:
    """Provenance of one record: the run's, and when this record was started."""
    return dict(run, record_started_at_utc=utc_now())
