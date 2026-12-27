"""Read upstream and local work in progress without fetching or changing checkouts."""
from pathlib import Path
import json
import re
import subprocess
import sys


def run(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8").strip()


def inspect(name):
    if not re.fullmatch(r"[A-Za-z0-9]+Wiz", name):
        raise ValueError(f"Bad project name {name}")
    repo = "BatchRouter/" + name
    print("\n" + repo, flush=True)
    metadata = json.loads(run("gh", "repo", "view", repo, "--json", "defaultBranchRef"))
    print("Default", metadata["defaultBranchRef"]["name"])
    print(run("gh", "api", "--paginate", f"repos/{repo}/branches?per_page=100",
              "--jq", '.[] | [.name,.commit.sha] | @tsv'))
    print("Open pull requests")
    print(run("gh", "api", "--paginate", f"repos/{repo}/pulls?state=open&per_page=100",
              "--jq", '.[] | [.number,.head.ref,.base.ref,.title] | @tsv') or "(none)")
    local = Path(__file__).resolve().parents[2] / name
    if not (local / ".git").exists():
        print("No sibling checkout found")
        return
    print("Local worktrees (do not publish this output)")
    trees = run("git", "-C", local, "worktree", "list", "--porcelain")
    for line in trees.splitlines():
        if line.startswith("worktree "):
            path = line.removeprefix("worktree ")
            print(path, run("git", "--no-optional-locks", "-C", path, "status", "-sb"))


if __name__ == "__main__":
    if not sys.argv[1:]:
        sys.exit("Pass one or more repository names, e.g. ShellWiz DesignWiz")
    for project in sys.argv[1:]:
        inspect(project)
