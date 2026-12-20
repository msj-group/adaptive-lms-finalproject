"""Two-person training board. A plan is readable offline but cannot grant a claim."""

import argparse
import base64
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO = "msj-group/adaptive-lms-finalproject"
BRANCH = "codex/ml-training-plan"
PATH = "ml/training/tasks.csv"
PLAN = Path(__file__).with_name("tasks.csv")
FIELDS = ("id", "lane", "task", "needs", "deliverable", "acceptance", "state", "owner")
READ = """
query Board($ref: String!, $path: String!) {
  viewer { login }
  repository(owner: "msj-group", name: "adaptive-lms-finalproject") {
    viewerPermission
    ref(qualifiedName: $ref) {
      id
      target { ... on Commit {
        oid
        file(path: $path) { object { ... on Blob { text } } }
      } }
    }
  }
}
"""
WRITE = """
mutation UpdateBoard($change: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $change) { commit { oid } }
}
"""


class BoardError(Exception):
    pass


def github(query, **variables):
    try:
        response = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "graphql", "--input", "-"],
            input=json.dumps({"query": query, "variables": variables}),
            capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
        )
        result = json.loads(response.stdout)
        if result.get("errors") or not result.get("data"):
            raise ValueError
        return result["data"]
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        if query == WRITE:
            raise BoardError("Update unconfirmed. Run list again before starting work.") from exc
        raise BoardError("Cannot read GitHub. Check connectivity and gh auth status.") from exc


def prerequisites(task, tasks):
    needs = task["needs"].split()
    if task["id"].startswith("D"):
        needs.extend(key for key in tasks if not key.startswith("D"))
    return set(needs) - {"-"}


def waiting(task, tasks):
    return sorted(key for key in prerequisites(task, tasks) if tasks[key]["state"] != "done")


def parse(text, selected=None):
    reader = csv.DictReader(io.StringIO(text), strict=True)
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise BoardError("Invalid board header.")
    tasks = {}
    for row in reader:
        key = row["id"]
        if (None in row or None in row.values() or key in tasks
                or not re.fullmatch(r"[ABCD][0-9]{2}", key)
                or row["lane"] not in {"A", "B"}
                or row["state"] not in {"open", "active", "done"}
                or (row["state"] == "open") != (row["owner"] == "")):
            raise BoardError("Invalid or duplicate board row.")
        tasks[key] = row
    expected = {f"{prefix}{i:02d}" for prefix, count in (("A", 8), ("B", 8), ("C", 2), ("D", 6))
                for i in range(1, count + 1)}
    if tasks.keys() != expected:
        raise BoardError("Incomplete or incompatible task list.")
    if selected and selected not in tasks:
        raise BoardError("Unknown task ID.")
    # Dependencies must precede their consumers. This also excludes cycles.
    seen = set()
    for key, task in tasks.items():
        if not prerequisites(task, tasks) <= seen:
            raise BoardError(f"Missing or out-of-order prerequisite for {key}.")
        if task["state"] != "open" and waiting(task, tasks):
            raise BoardError(f"Unfinished prerequisite for {key}.")
        seen.add(key)
    return tasks


def serialize(tasks):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(tasks.values())
    return output.getvalue()


def show(tasks, key=None):
    print("ID   Lane  Status   Owner                 Task")
    for task in tasks.values():
        if key and task["id"] != key:
            continue
        needs = waiting(task, tasks)
        status = ("blocked" if needs else "ready") if task["state"] == "open" else task["state"]
        print(f"{task['id']}    {task['lane']}   {status:<8} {task['owner'] or '-':<21} {task['task']}")
        if key:
            print("Output:", task["deliverable"])
            print("Done when:", task["acceptance"])
            print("Waiting for:", " ".join(needs) or "-")
    if not key:
        done = sum(row["state"] == "done" for row in tasks.values())
        print(f"{done}/{len(tasks)} done")


def change(tasks, action, key, actor):
    task = tasks[key]
    if task["state"] == "done":
        raise BoardError(f"{key} is already complete.")
    if action == "claim":
        if task["state"] != "open":
            raise BoardError(f"{key} is held by {task['owner']}.")
        needs = waiting(task, tasks)
        if needs:
            raise BoardError(f"{key} is blocked by {' '.join(needs)}.")
        task.update(state="active", owner=actor)
    else:
        if task["state"] != "active" or task["owner"].casefold() != actor.casefold():
            raise BoardError(f"Only the active owner can release or finish {key}.")
        if action == "release":
            task.update(state="open", owner="")
        elif action == "done":
            task["state"] = "done"


def online(args):
    data = github(READ, ref="refs/heads/" + BRANCH, path=PATH)
    repo = data["repository"]
    ref = repo and repo["ref"]
    if not ref or not ref["target"]["file"]:
        raise BoardError(f"Shared board unavailable on {REPO}/{BRANCH}. No local claim made.")
    actor = data["viewer"]["login"]
    target = ref["target"]
    blob = target["file"]["object"]
    if not blob or not blob.get("text"):
        raise BoardError("Cannot read the board file.")
    tasks = parse(blob["text"], args.task)
    print(f"GitHub  {REPO}  {BRANCH}  {target['oid'][:8]}  @{actor}")

    if args.action != "list":
        if repo["viewerPermission"] not in {"WRITE", "MAINTAIN", "ADMIN"}:
            raise BoardError("The active GitHub account needs repository write access.")
        change(tasks, args.action, args.task, actor)
        text = serialize(tasks)
        # A new head invalidates the entire read, including ownership and prerequisites.
        # Never retry a failed mutation automatically.
        result = github(WRITE, change={
            "branch": {"id": ref["id"]},
            "expectedHeadOid": target["oid"],
            "message": {"headline": f"Training board: {args.action} {args.task} by @{actor}"},
            "fileChanges": {"additions": [
                {"path": PATH, "contents": base64.b64encode(text.encode()).decode("ascii")}
            ]},
        })
        print("Confirmed commit", result["createCommitOnBranch"]["commit"]["oid"][:8])

    show(tasks, args.task)


def shared(args):
    """One actual filesystem shared by both users. Never sync independent copies."""
    path = args.shared.resolve()
    if path == PLAN.resolve() or path.suffix != ".csv":
        raise BoardError("Choose a separate .csv board on the shared filesystem.")
    if args.action == "list":
        print("Local file only. Use --github for the live team board.", path)
        show(parse(path.read_text("utf-8"), args.task), args.task)
        return
    template = PLAN.read_text("utf-8")
    if any(row["state"] != "open" for row in parse(template).values()):
        raise BoardError("This checkout uses the GitHub board. Use --github for changes.")
    if args.action == "init":
        with path.open("x", encoding="utf-8", newline="") as out:
            out.write(template)
        print("Created board", path)
        return
    print("Shared file", path)
    actor = github("query { viewer { login } }")["viewer"]["login"]
    print("GitHub account", actor)
    # The exclusive file doubles as the replacement. A successful rename
    # releases the lock, so never unlink it after that point.
    lock = path.with_suffix(".csv.lock")
    try:
        handle = lock.open("x", encoding="utf-8", newline="")
    except FileExistsError as exc:
        raise BoardError("Board is locked. Refresh before retrying.") from exc
    try:
        with handle:
            tasks = parse(path.read_text("utf-8"), args.task)
            change(tasks, args.action, args.task, actor)
            handle.write(serialize(tasks))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(lock, path)
    except Exception:
        lock.unlink()
        raise
    show(tasks, args.task)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "list", "claim", "release", "done", "init"))
    parser.add_argument("task", nargs="?", type=str.upper)
    storage = parser.add_mutually_exclusive_group()
    storage.add_argument("--shared", type=Path, help="Use one common CSV on a shared filesystem.")
    storage.add_argument("--github", action="store_true", help="Write actions commit to the dedicated GitHub branch.")
    args = parser.parse_args()
    if args.action in {"claim", "release", "done"} and not args.task:
        parser.error("A task ID is required.")
    if args.action == "init" and (not args.shared or args.task):
        parser.error("init requires --shared PATH and no task ID.")
    if args.action == "plan" and (args.shared or args.github):
        parser.error("Use list for current shared state.")
    if args.action != "plan" and not (args.shared or args.github):
        parser.error("Choose the team's single board with --shared PATH or --github.")
    try:
        if args.action == "plan":
            print("OFFLINE PLAN ONLY. Use list to verify live ownership.")
            show(parse(PLAN.read_text("utf-8"), args.task), args.task)
        elif args.shared:
            shared(args)
        else:
            online(args)
    except (BoardError, OSError, csv.Error, ValueError) as exc:
        print(f"Board error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
