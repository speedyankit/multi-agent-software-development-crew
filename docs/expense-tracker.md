# Build a student expense tracker

This walkthrough gives the crew a Git project with a starter app and a test contract. The starter accepts zero amounts. The crew fixes that bug and the verifier checks rejection of invalid amounts, record persistence, and the total.

From the crew repository, create the target project and record an initial commit. Git needs a configured name and email to create the commit.

```sh
git init ../student-expense-tracker
cp examples/expense-starter.py ../student-expense-tracker/expenses.py
cp examples/verify_expenses.py ../student-expense-tracker/test_expenses.py
git -C ../student-expense-tracker add expenses.py test_expenses.py
git -C ../student-expense-tracker commit -m "Add the starter tracker and acceptance tests"
python3 dashboard.py --repo ../student-expense-tracker \
  --verify "python3 \"$(pwd)/examples/verify_expenses.py\""
```

For a local model, start the server described in the [README](../README.md) and append `--provider local --model local-coder --timeout 600` to the dashboard command. [Qwen2.5-Coder-3B-Instruct GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF) is one option. The Q4_K_M file is approximately 2 GB, and a CPU run may take several minutes.

Open [http://127.0.0.1:3000](http://127.0.0.1:3000), choose **Live agents**, and paste the contents of [expense-repair-task.txt](../examples/expense-repair-task.txt). Wait for the Verifier and Reviewer reports. Open **Download patch** to keep the changes.

To ask the crew to write the application from the start, commit only the test file and use [expense-implementation-task.txt](../examples/expense-implementation-task.txt). To ask for the app, tests, and README together, start from an empty commit and use [expense-task.txt](../examples/expense-task.txt). Keep the verification command pointed at the acceptance script outside the target repository.

To run the app, change into the **Saved worktree** shown below the run. If the stages passed, try these commands.

```sh
python3 expenses.py add 120.50 "Lunch"
python3 expenses.py list
python3 expenses.py total
python3 -m unittest discover -v
```

To incorporate the generated code into another worktree based on the same commit, run `git apply --check /path/to/crew-run.patch` first, then `git apply /path/to/crew-run.patch` after reviewing the patch. When finished with a saved worktree, use `git worktree remove /path/to/saved-worktree` after saving any changes you want to keep.

## Verified run

In a live run with Qwen2.5-Coder-3B-Instruct and llama.cpp, the starter failed its acceptance suite. The crew changed one comparison in `expenses.py`, and the verifier then passed all three tests. The reviewer completed the run. The dashboard exported the patch, which applied to a clean copy where the independent checks passed again.
