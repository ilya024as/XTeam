# GitHub reconciliation plan (approval required)

Status: **NEEDS_APPROVAL** — no commit, push, merge, rebase or force operation
has been executed.
Date: 2026-12-06

## 1. Measured state

| Item | Value |
|---|---|
| canonical root | `/data/data/com.termux/files/home/XGPT` |
| local branch | `arena/2c1e7357-xgpt` |
| local HEAD | `23dc84e54d0f100a7498b4e517246894ca124ae8` (2026-12-04) |
| remote | `https://github.com/Ily024/XGPT.git` |
| `origin/main` | `d61655d` (2026-11-23) |
| merge base | `942f2ea9ad12` |
| divergence | 58 local-only commits, 3 main-only commits |
| local working tree | 113 dirty paths / 45 untracked at the time of the last scan; all preserved |
| local vs main diff | 236 files, +75,157 / −2,251 (merge-base…HEAD, before the current dirty work) |
| `gh` CLI | not installed |
| remote main additions | `providers/freetoken_pool.py` (1,261 lines), `test_freetoken_and_suite.py`, and edits to `launcher.py`, `security.py`, `schemas.py`, `Installer.py`, `request.py`, `device/termux.py`, `device/registry.py`, `router.py` |
| overlapping files | `App.tsx`, `styles.css`, `routes.py` (conflicts are likely) |

The remote `2ccd5a6` commit is a parallel "FreeToken AI pool + Blue/Black UI"
stack. It conflicts with the local architecture rule C3 (no parallel system):
the local tree already has a native `free_tier.py` ledger wired into `router.py`
and a blue/black theme layer, while the remote adds a second 1,261-line pool.

## 2. Recommended strategy

Do **not** merge `origin/main` into the dirty working tree, and do **not**
force-push `main`.

1. **Freeze and review the local work.** Run the full gate, inspect
   `git diff --check`, and commit the source/docs/tests on
   `arena/2c1e7357-xgpt` in reviewable commits. Generated artifacts
   (`android/app/build`, `runtime.zip`, `Core/frontend/dist`, `node_modules`,
   `.venv`) stay ignored.
2. **Push the branch** (no force):
   `git push -u origin arena/2c1e7357-xgpt`.
3. **Create a reconciliation branch from the pushed branch**, not from
   `main`:
   `git switch -c reconcile/main-2026-12 arena/2c1e7357-xgpt`.
4. **Merge `origin/main` once** and resolve the three overlapping files by
   keeping the local architecture (single `create_app`, single DB, single
   event path, native `free_tier.py`). Do not import
   `providers/freetoken_pool.py` unless it is first reduced to a thin adapter
   over the existing ledger and passes C3 review.
5. **Run the full backend/frontend gates on the merge result**, not on either
   side alone. Record the commands and exit codes in
   `Core/docs/XGPT-VERIFICATION-LOG.md`.
6. **Open a pull request** from the reconciliation branch to `main`, with the
   diff and test evidence. Merge only after review; never force-push `main`.

If the owner prefers a linear history, replace step 4 with a rebase of the
reconciliation branch onto `origin/main`; the conflict set is the same, but a
rebase rewrites local commits and is therefore a separate approval.

## 3. Why not simply fast-forward `main`

`main` is not an ancestor of the local branch: it has 3 commits the local
branch does not contain, including the parallel FreeToken stack. A
fast-forward is impossible; a force-push would discard those commits and
violate the repository protection rules.

## 4. Commands that would be run (not yet run)

```sh
# 1. verify and commit locally (explicit approval required)
cd /data/data/com.termux/files/home/XGPT
git diff --check
# stage only reviewed source/docs/tests; never build artifacts
git add Core android Installer.py request.py Xgpt
git commit -m "feat: PTY terminal, evidence-based readiness and midnight IA"

# 2. publish the branch
git push -u origin arena/2c1e7357-xgpt

# 3. reconcile on a new branch
git switch -c reconcile/main-2026-12 arena/2c1e7357-xgpt
git merge origin/main
# resolve App.tsx / styles.css / routes.py by keeping the single-system design
git diff --check
# run the full gates here

# 4. publish the reconciliation branch and open a PR
git push -u origin reconcile/main-2026-12
```

## 5. Approval questions

- Approve committing the current working tree on
  `arena/2c1e7357-xgpt` and pushing that branch? (No `main` write.)
- Approve creating `reconcile/main-2026-12`, merging `origin/main`, and
  keeping the local single-system architecture while rejecting the parallel
  `freetoken_pool.py`?
- Or should the remote FreeToken stack be reviewed first as a separate
  proposal before any merge?

No Git history has been changed. The working tree, all untracked files, and
all local commits are intact.
