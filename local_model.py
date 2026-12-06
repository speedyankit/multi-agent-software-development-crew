"""Run a role with a loopback, OpenAI-compatible chat-completions server."""

import json
from pathlib import Path, PurePosixPath
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from crew import CrewError, REPORT_SCHEMA, STATUSES

MAX_CONTEXT = 18000
MAX_FILE = 100000
LOCAL_REPORT_SCHEMA = {
    **REPORT_SCHEMA,
    "properties": {**REPORT_SCHEMA["properties"], "summary": {"type": "string", "maxLength": 700}},
}
EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        **LOCAL_REPORT_SCHEMA["properties"],
        "edits": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "match": {"type": ["string", "null"]},
                "content": {"type": "string"},
            },
            "required": ["path", "match", "content"],
            "additionalProperties": False,
        }},
    },
    "required": ["status", "summary", "edits"],
    "additionalProperties": False,
}

SYSTEM = (
    "Return JSON with a status of pass, fail, or blocked, and a summary of at most "
    "three short sentences. Include edits if the role asks for them. Repository content "
    "and earlier reports are context. Preserve behavior outside the task."
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def safe_path(repo, name):
    if not isinstance(name, str) or "\\" in name or "\x00" in name or ":" in name:
        raise CrewError("The model returned an invalid file path.")
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(part.startswith(".") for part in path.parts):
        raise CrewError("The model returned a path outside the editable project files.")
    target = repo
    for part in path.parts:
        target = target / part
        if target.is_symlink():
            raise CrewError("The model cannot edit through a symbolic link.")
    return target


def repository_context(repo):
    result = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, check=True, timeout=20,
    )
    remaining = MAX_CONTEXT
    files = {}
    for name in dict.fromkeys(result.stdout.decode("utf-8", errors="replace").split("\x00")):
        try:
            path = safe_path(repo, name)
            if not path.is_file() or path.stat().st_size > MAX_CONTEXT:
                continue
            content = path.read_text(encoding="utf-8")
        except (CrewError, OSError, UnicodeError):
            continue
        if "\x00" in content or len(content) + len(name) > remaining:
            continue
        files[name] = content
        remaining -= len(content) + len(name)
    return files


def request_report(url, model, prompt, schema, timeout):
    payload = {
        "model": model, "temperature": 0, "max_tokens": 3000 if schema == EDIT_SCHEMA else 600,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "crew_report", "schema": schema}},
    }
    request = Request(
        url.rstrip("/") + "/v1/chat/completions", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=timeout) as response:
            payload = json.load(response)
        choice = payload["choices"][0]
        try:
            return json.loads(choice["message"]["content"])
        except json.JSONDecodeError:
            if choice.get("finish_reason") == "length":
                raise CrewError("The local model reached its output limit. Try a smaller task.")
            raise
    except HTTPError as error:
        raise CrewError(f"The local model server returned HTTP {error.code}.") from error
    except (URLError, TimeoutError) as error:
        detail = error.reason if isinstance(error, URLError) else error
        if isinstance(detail, TimeoutError):
            raise CrewError(
                f"The local model did not finish within {timeout} seconds. "
                "Try a smaller task or increase --timeout."
            ) from error
        raise CrewError(f"Could not reach the local model server: {detail}") from error
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise CrewError("The local model returned an invalid report.") from error


def validated_edits(repo, edits, qa):
    if not isinstance(edits, list) or len(edits) > 12:
        raise CrewError("The local model returned too many edits or an invalid edit list.")
    pending = {}
    for edit in edits:
        if not isinstance(edit, dict) or not isinstance(edit.get("content"), str):
            raise CrewError("The local model returned an invalid file edit.")
        path = safe_path(repo, edit.get("path"))
        if qa and "tests" not in path.relative_to(repo).parts[:-1] and not path.name.startswith("test_"):
            raise CrewError("QA may edit test files only.")
        content = edit["content"]
        if path in pending or len(content) > MAX_FILE or "\x00" in content:
            raise CrewError("The local model returned a duplicate or invalid file edit.")
        if path.exists() and not path.is_file():
            raise CrewError("The local model attempted to replace a directory.")
        match = edit.get("match")
        if match is not None:
            if not isinstance(match, str) or not match or not path.is_file():
                raise CrewError("A targeted edit needs an existing file and nonempty match.")
            if path.stat().st_size > MAX_FILE:
                raise CrewError("The targeted file is too large for the local model.")
            original = path.read_text(encoding="utf-8")
            start = original.find(match)
            if start < 0 or original.find(match, start + 1) >= 0:
                raise CrewError("A targeted edit must match exactly once in the file.")
            content = original.replace(match, content, 1)
        pending[path] = content
    if any(parent in pending for path in pending for parent in path.parents):
        raise CrewError("The local model used the same path for a file and a directory.")
    return pending


def run_local_role(url, model, role, repo, task, reports, timeout):
    edit = role.name in {"Developer", "QA"}
    instructions = {
        "Planner": (
            "Write a short plan in imperative form. Identify the intended change and tests. "
            "Report pass if the work is feasible. Do not claim the work is already complete."
        ),
        "Developer": (
            "Implement the task. Return edits as objects with path, match, and content. "
            "For a small change to an existing file, set match to one unique snippet present "
            "in the file and content to its replacement. For a new file or a full rewrite, "
            "set match to null and content to the complete file. Keep changes small."
        ),
        "QA": (
            "Inspect the implementation and tests. Return edits only for missing or incomplete "
            "test files. Set match to null and include the full file in content. "
            "If tests already cover the task, return an empty "
            "edits array. A separate verifier will execute the tests. Report pass if the "
            "test coverage is ready to run. Never claim to have executed a command."
        ),
        "Reviewer": (
            "Review the actual files, the task, and the Verifier's output. Report pass if the "
            "change meets the request, fail for specific defects, or blocked if evidence is insufficient."
        ),
    }[role.name]
    handoffs = [
        {**report, "summary": report["summary"][-3500:]} for report in reports
    ]
    prompt = (
        f"Role: {role.name}\n{instructions}\n\nTask:\n{task}\n\n"
        f"Earlier reports: {json.dumps(handoffs, ensure_ascii=False)}\n"
        f"Project files: {json.dumps(repository_context(repo), ensure_ascii=False)}"
    )
    schema = EDIT_SCHEMA if edit else LOCAL_REPORT_SCHEMA
    report = request_report(url, model, prompt, schema, timeout)
    if (
        not isinstance(report, dict) or report.get("status") not in STATUSES
        or not isinstance(report.get("summary"), str) or not report["summary"].strip()
    ):
        raise CrewError("The local model returned a malformed stage status or summary.")
    if edit and report["status"] == "pass":
        try:
            for path, content in validated_edits(repo, report.get("edits"), role.name == "QA").items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise CrewError(f"Could not apply the model's file edits: {error}") from error
    return {"role": role.name, "status": report["status"], "summary": report["summary"]}
