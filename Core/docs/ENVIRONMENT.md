# In-app shell and Linux environment

`Core/xgpt_os/device/environment.py` is the single place that answers:

1. **What am I running on right now?** — host (`termux` / `proot` / `linux`),
   `$PREFIX`, the real shell, `proot-distro`, installed rootfs aliases, Python,
   Node, Termux:API and `rish`.
2. **Can XGPT install a Linux userspace?** — only through the allowlisted
   `proot-distro install <distro>` argv for a fixed distribution list.
3. **What is actually happening?** — the install job is written to
   `data_dir/environment/install-state.json` and the real process output to
   `data_dir/environment/install.log`; the UI polls and shows those lines.

Nothing here invents a percentage. A long install runs in a daemon thread, and
the job state moves `IDLE → INSTALLING → COMPLETED|FAILED` with the real exit
code. The same job record carries an `operation` (`bootstrap` for the
`proot-distro` prerequisite, `distro` for the Linux rootfs), so the UI can show
which of the two is running without a second status channel.

A timed-out install is not left running: the child process group is killed and
reaped, the job is marked `FAILED`, and the previous log is rotated to
`install.log.1` so the failed evidence survives. Common failures (no network,
no disk space, already installed, permission denied) are classified into a
short Persian cause; the raw log remains available below it. If the runtime is
killed mid-install, the next `EnvironmentManager` marks the leftover
`INSTALLING` state `FAILED` instead of showing progress forever.

## Bootstrapping without Termux commands

The user asked XGPT to install and start its own environment. On Termux the
missing prerequisite is handled by `environment.bootstrap`, whose only argv is
`<prefix>/bin/pkg install -y proot-distro`. It is approval-gated, writes the
same real log, and refuses on a non-Termux host instead of guessing a package
manager. Once it completes, `detect()` sees `proot-distro` and the normal
distribution installer becomes available.

## Detection is evidence, not naming

- `proot_distro` comes from `shutil.which("proot-distro")`.
- Installed distributions are read from both layouts: the legacy
  `$PREFIX/var/lib/proot-distro/installed-rootfs/<alias>` and the proot-distro
  5.x `$PREFIX/var/lib/proot-distro/containers/<alias>/rootfs`. A container
  directory without a `rootfs` is not counted.
- Python/Node show the first line of `<binary> --version` (or the resolved path
  when the binary does not answer `--version`).
- Termux:API and Shizuku are reported only when their binaries exist.

## Typed actions

| Action | Risk | Behaviour |
| --- | --- | --- |
| `environment.status` | LOW | Read-only; returns the measured host and install job. |
| `environment.bootstrap` | HIGH | Approval-gated; on Termux runs the fixed `pkg install -y proot-distro` argv so XGPT can provision its own prerequisite. Refuses on non-Termux hosts. |
| `environment.install` | HIGH | Approval-gated; validates the distribution against `ALLOWED_DISTROS`, starts the job and returns immediately. |
| `environment.exec` | HIGH | Approval-gated; runs inside an **installed** distro via `proot-distro login <distro> -- <command>`. Default mode is argv-only (a string is split with `shlex.split`; no shell interprets it). `shell: true` — used by the owner-facing terminal and on by default there — becomes `... -- sh -lc <command>` **inside the container**, so pipes, redirects and `&&` work while the host never executes the string. Output is capped and secret-redacted. |

`environment.install` is not model-callable: the assistant can describe and
plan, but a human approves the actual installation. `environment.exec` **is**
offered to the model (through `APPROVAL_GATED_MODEL_TOOLS`) because it is the
way the assistant builds and tests inside the Linux environment; every call
still stops at a single-use owner approval. The existing
`ExecutionGateway`/`PolicyEngine`/`ApprovalManager` boundary is unchanged.

## API and dashboard

- `GET /api/v1/environment` (session-protected) returns
  `{environment, runtime}` where `runtime` is the canonical runtime snapshot.
- The **محیط اجرا** view in `Core/frontend/src/EnvironmentPanel.tsx` shows the
  measured facts, selects an actually installed distribution (not a stale
  default), offers one-click safe probes, an explicit in-container shell mode,
  quick commands, the approval-driven install button and the live log.

## Non-goals

- No second backend, port, database or shell service is created.
- No arbitrary host command string is accepted; install/bootstrap remain fixed
  argv. Container shell mode is still one explicit, owner-approved action.
- A missing `proot-distro` is reported with the exact `pkg install proot-distro`
  step instead of pretending Linux is available.
