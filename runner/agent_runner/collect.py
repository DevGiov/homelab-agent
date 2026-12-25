"""Runs in a protected area of its own, with the system python, after a job: turns the worktree into one commit.

    collect.py '{"worktree", "repository", "admin", "scratch", "base", "message", "name", "email"}'

Git enters what it finds in a worktree, and what it finds may name programs to run: that is why this is not done outside.
On stdout one line of JSON (`commit` or null, `removed`: the repositories found inside, `skipped`: what git could not
read), then a pack with the objects of the commit. The runner trusts none of it (`harvest`). Standard library only.
"""
import json
import os
import shutil
import subprocess
import sys

QUIET = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def main(given):
    worktree, scratch = given["worktree"], given["scratch"]

    def find(*tests):
        return subprocess.run(["find", ".", *tests], cwd=worktree, stdout=subprocess.PIPE, check=False).stdout

    # What a job may have closed, or left where git would wait forever or enter another repository
    find("-type", "d", "!", "-perm", "-700", "-exec", "chmod", "u+rwx", "{}", ";")
    find("-type", "f", "!", "-perm", "-400", "-exec", "chmod", "u+r", "{}", ";")
    find("!", "-type", "f", "!", "-type", "d", "!", "-type", "l", "-delete")
    nested = find("-mindepth", "1", "-path", "./.git", "-prune", "-o", "-iname", ".git", "-prune", "-print0", "-exec", "rm", "-rf", "{}", ";")

    os.makedirs(os.path.join(scratch, "objects"))
    os.makedirs(os.path.join(scratch, "refs"))
    with open(os.path.join(scratch, "HEAD"), "w") as head:
        head.write("ref: refs/heads/job\n")
    shutil.copyfile(os.path.join(given["repository"], "config"), os.path.join(scratch, "config"))
    index = os.path.join(given["admin"], "index")
    if os.path.exists(index):  # with it git reads again only what has changed
        shutil.copyfile(index, os.path.join(scratch, "index"))
    env = dict(os.environ, GIT_DIR=scratch, GIT_WORK_TREE=worktree, **QUIET,
               GIT_ALTERNATE_OBJECT_DIRECTORIES=os.path.join(given["repository"], "objects"),
               GIT_AUTHOR_NAME=given["name"], GIT_AUTHOR_EMAIL=given["email"],
               GIT_COMMITTER_NAME=given["name"], GIT_COMMITTER_EMAIL=given["email"])

    def git(*args, **more):
        return subprocess.run(["git", *args], cwd=worktree, env=env, stdout=subprocess.PIPE, **more)

    def line(*args):
        return git(*args, check=True).stdout.decode().strip()

    added = git("add", "--all", "--ignore-errors", stderr=subprocess.PIPE, check=False)
    skipped = added.stderr.decode(errors="replace").splitlines()[:20] if added.returncode else []
    tree, commit = line("write-tree"), None
    if tree != line("rev-parse", given["base"] + "^{tree}"):
        commit = line("commit-tree", tree, "-p", given["base"], "-m", given["message"])
    result = {"commit": commit, "removed": nested.decode(errors="replace").split("\0")[:20], "skipped": skipped}
    print(json.dumps({**result, "removed": [name for name in result["removed"] if name]}), flush=True)
    if commit:
        pack = subprocess.run(["git", "pack-objects", "--revs", "--stdout", "-q"], cwd=worktree, env=env,
                              input=f"{commit}\n^{given['base']}\n".encode(), check=False)
        return pack.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main(json.loads(sys.argv[1])))
