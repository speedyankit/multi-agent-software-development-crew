"""Command-line interface for the development crew."""

import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

SAMPLE_FEATURE = (
    "Build a CLI expense tracker with JSON persistence. Provide add, list, and total "
    "commands, reject non-positive amounts, and store money as integer cents."
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the CrewAI software development crew.")
    parser.add_argument("feature", nargs="?", default=SAMPLE_FEATURE, help="Feature to implement")
    parser.add_argument(
        "--workspace", type=Path, default=Path("workspace"),
        help="Artifact directory for this run (default: ./workspace)",
    )
    args = parser.parse_args(argv)
    if not args.feature.strip():
        parser.error("the feature prompt cannot be empty")

    load_dotenv(Path.cwd() / ".env")
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        print("Set OPENAI_API_KEY in the environment or in .env.", file=sys.stderr)
        return 2

    model = os.getenv("OPENAI_MODEL_NAME", "").strip() or "gpt-4o"
    previous_storage = os.environ.get("CREWAI_STORAGE_DIR")
    try:
        with TemporaryDirectory(prefix="dev-crew-storage-") as storage:
            os.environ["CREWAI_STORAGE_DIR"] = storage
            try:
                from crewai import LLM
                from .crew import run
                from .tools import Workspace, require_qa_image

                require_qa_image()
                with Workspace(args.workspace) as workspace:
                    llm = LLM(
                        model=f"openai/{model.removeprefix('openai/')}", api_key=key,
                        timeout=45, max_retries=0,
                    )
                    result = run(workspace, args.feature.strip(), llm)
            finally:
                if previous_storage is None:
                    os.environ.pop("CREWAI_STORAGE_DIR", None)
                else:
                    os.environ["CREWAI_STORAGE_DIR"] = previous_storage
    except KeyboardInterrupt:
        print("Interrupted. Partial artifacts are available in the workspace.", file=sys.stderr)
        return 130
    except Exception as error:
        message = str(error).replace(key, "[redacted]")
        print(f"Crew failed in {args.workspace.absolute()}: {message}", file=sys.stderr)
        return 2

    print(f"Final review: {result.status} ({result.iterations} iteration(s))")
    print(f"Generated files in {args.workspace.absolute()}:")
    for path in result.files:
        print(f"  {path}")
    return 0 if result.status == "APPROVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
