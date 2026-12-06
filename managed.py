"""Manage isolated live runs and capture independent verification evidence."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from crew import CrewError, REPORT_SCHEMA, ROLES, Role, run_pipeline, run_role
from local_model import run_local_role

VERIFIER = Role("Verifier", "workspace-write", "")
LIVE_ROLES = ROLES[:3] + (VERIFIER,) + ROLES[3:]
MAX_PATCH_BYTES = 2 * 1024 * 1024


def git(repo, *args, **kwargs):
    result = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False,
        timeout=60, **kwargs,
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise CrewError(message or "Git could not complete the operation.")
    return result.stdout


def verify(repo, command, timeout):
    # Keep the verifier independent from agent status reports and dashboard input.
    env = {
        key: value for key, value in os.environ.items()
        if key in {"PATH", "SystemRoot", "PATHEXT", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL"}
    }
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with TemporaryDirectory(prefix="crew-verification-") as directory:
        log_path = Path(directory) / "test.log"
        with log_path.open("w+b") as log:
            result = subprocess.run(
                command, cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, timeout=timeout, check=False,
            )
            size = log.tell()
            log.seek(max(0, size - 12000))
            evidence = log.read().decode("utf-8", errors="replace").strip()
    if size > 12000:
        evidence = "(Output tail)\n" + evidence
    if not evidence:
        evidence = "The command printed no output."
    return {
        "role": VERIFIER.name,
        "status": "pass" if result.returncode == 0 else "fail",
        "summary": f"{' '.join(command)} exited with {result.returncode}.\n\n{evidence}",
    }


def snapshot_patch(repo, base):
    with TemporaryDirectory(prefix="crew-git-index-") as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory) / "index"))
        git(repo, "read-tree", base, env=env)
        git(repo, "add", "-A", "--", ".", env=env)
        return git(repo, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--binary", base, "--", env=env)


def run_managed(task, on_stage, artifact, run_id, *, repo, worktrees, command,
                timeout, model, codex=None, local_url=None):
    base = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    worktree = worktrees / run_id
    worktrees.mkdir(parents=True, exist_ok=True)
    git(repo, "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", "--", str(worktree), base)
    artifact(worktree=str(worktree), base=base)

    with TemporaryDirectory(prefix="crew-managed-") as directory:
        scratch = Path(directory)
        (scratch / "report-schema.json").write_text(json.dumps(REPORT_SCHEMA), encoding="utf-8")

        def execute(role, task, reports):
            if role == VERIFIER:
                return verify(worktree, command, timeout)
            if local_url:
                return run_local_role(local_url, model, role, worktree, task, reports, timeout)
            return run_role(codex, role, worktree, model, task, reports, scratch, timeout)

        try:
            return run_pipeline(task, execute, on_stage, LIVE_ROLES)
        finally:
            patch = snapshot_patch(worktree, base)
            if len(patch) > MAX_PATCH_BYTES:
                artifact(patch_note="Patch export exceeds 2 MiB. Use Git in the saved worktree.")
            elif patch:
                artifact(patch=patch.decode("utf-8", errors="surrogateescape"))
            else:
                artifact(patch_note="This run produced no file changes.")
