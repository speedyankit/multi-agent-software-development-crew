"""Run scripted agents against an isolated shipping fee fixture."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import sleep

from crew import run_pipeline

TASK = "Make standard shipping free on orders of $50.00 or more."
SCENARIOS = {
    "fix": "Fix the shipping threshold",
    "regression": "Catch a shipping regression",
}
FIXTURE = Path(__file__).with_name("demo_fixture")


def run_demo(scenario, on_stage, pause=0.55):
    with TemporaryDirectory(prefix="crew-demo-") as directory:
        repo = Path(directory)
        for name in ("shipping.py", "test_shipping.py"):
            shutil.copyfile(FIXTURE / name, repo / name)
        implementation = repo / "shipping.py"
        original = implementation.read_text(encoding="utf-8")

        def execute(role, task, reports):
            sleep(pause)
            status = "pass"
            if role.name == "Planner":
                summary = (
                    "Update the shipping fee boundary in shipping.py. "
                    "Orders at 4,999 cents must keep the 499-cent fee. "
                    "Orders at 5,000 cents and above must ship for free."
                )
            elif role.name == "Developer":
                replacement = (
                    "subtotal_cents >= FREE_SHIPPING_THRESHOLD" if scenario == "fix"
                    else "subtotal_cents >= FREE_SHIPPING_THRESHOLD - 1"
                )
                implementation.write_text(
                    original.replace("subtotal_cents > FREE_SHIPPING_THRESHOLD", replacement),
                    encoding="utf-8",
                )
                summary = f"Updated the condition in shipping.py.\n\n{replacement}"
            elif role.name == "QA":
                result = subprocess.run(
                    [sys.executable, "-m", "unittest", "-v", "test_shipping"],
                    cwd=repo, capture_output=True, text=True, timeout=10, check=False,
                )
                status = "pass" if result.returncode == 0 else "fail"
                summary = f"python -m unittest -v test_shipping exited with {result.returncode}.\n\n"
                summary += (result.stdout + result.stderr).strip()
            else:
                source = implementation.read_text(encoding="utf-8")
                if "subtotal_cents >= FREE_SHIPPING_THRESHOLD:" in source:
                    summary = (
                        "The comparison includes 5,000 cents and preserves the fee below "
                        "the threshold. All three boundary checks passed."
                    )
                else:
                    status = "fail"
                    summary = "shipping.py does not use the expected inclusive boundary."
            return {"role": role.name, "status": status, "summary": summary}

        return run_pipeline(TASK, execute, on_stage)
