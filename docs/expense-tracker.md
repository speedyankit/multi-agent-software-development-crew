# Build a student expense tracker

This walkthrough uses a blank Git project and the independent acceptance checks in `examples/verify_expenses.py`. The checks test record persistence, the total, and rejection of invalid amounts.

From the crew repository, create the target project and record an initial commit. Git needs a configured name and email to create the commit.

```sh
git init ../student-expense-tracker
git -C ../student-expense-tracker commit --allow-empty -m "Start expense tracker"
python3 dashboard.py --repo ../student-expense-tracker \
  --verify "python3 \"$(pwd)/examples/verify_expenses.py\""
```

For a local model, start the server described in the [README](../README.md) and append `--provider local --model local-coder --timeout 600` to the dashboard command. [Qwen2.5-Coder-3B-Instruct GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF) is one option. The Q4_K_M file is approximately 2 GB, and a CPU run may take several minutes.

Open [http://127.0.0.1:3000](http://127.0.0.1:3000), choose **Live agents**, and paste the contents of [expense-task.txt](../examples/expense-task.txt). Wait for the Verifier and Reviewer reports. Open **Download patch** to keep the changes.

To run the app, change into the **Saved worktree** shown below the run. If the stages passed, try these commands.

```sh
python3 expenses.py add 120.50 "Lunch"
python3 expenses.py list
python3 expenses.py total
python3 -m unittest discover -v
```

To incorporate the generated code into another worktree based on the same commit, run `git apply --check /path/to/crew-run.patch` first, then `git apply /path/to/crew-run.patch` after reviewing the patch. When finished with a saved worktree, use `git worktree remove /path/to/saved-worktree` after saving any changes you want to keep.
