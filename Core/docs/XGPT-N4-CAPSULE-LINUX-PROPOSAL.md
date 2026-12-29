# N.4 — Capsule-owned Linux runtime: feasibility and approval package

Status: **BLOCKED** — see §5; superseded in strategy by `XGPT-LINUX-RUNTIME-STRATEGY.md` (Debian-first two-plane). The owner approved Option A on 2026-12-06,
but a measured AOSP SELinux rule makes the approved extraction path
impossible at `targetSdk 34`.
Date: 2026-12-06
Revision: `23dc84e54d0f100a7498b4e517246894ca124ae8` (working tree)

This document records measured feasibility only. No APK was rebuilt, no
device mutation was executed, and no rootfs or proot binary was added to the
repository.

## 1. Measured evidence on this device

| Fact | Measured value | Command |
|---|---|---|
| proot binary | 254 KB, Termux package 5.1.107.102 | `ls -lh $PREFIX/bin/proot` |
| proot linkage | `libtalloc.so.2`, `libandroid-shmem.so`, `libc.so`; RUNPATH `/data/data/com.termux/files/usr/lib` | `readelf -d` |
| support libraries | `libtalloc.so.2.5.0` 33 KB, `libandroid-shmem.so` 15 KB | `ls -lh $PREFIX/lib` |
| proot license | GNU GPL v2 | `$PREFIX/share/doc/proot/copyright` |
| existing Debian rootfs | 609 MB installed, real `uname -a` returns `aarch64 GNU/Linux` | `du -sh`, `proot-distro login debian -- uname -a` |
| existing Ubuntu rootfs | 1.4 GB installed | `du -sh` |
| free storage | 383 GB | device report |
| Alpine minirootfs 3.22.2 aarch64 | 3.8 MB compressed, 8.8 MB extracted, SHA-256 `6bf491907b705caa5fc65773fbbc1d0954530b6c455d4446f670a4c1fdcea489` | downloaded to the approved temp dir and verified with `sha256sum` |
| Alpine under proot | `ID=alpine`, `VERSION_ID=3.22.2`, `aarch64`, `uid=0(root)` | `proot ... /bin/sh -c 'cat /etc/os-release; uname -m; id'` |
| package installation | `apk add --no-cache bash` exit 0, `bash` runs, 12 MiB / 20 packages | inside the temporary Alpine rootfs |

The Alpine probe ran from
`/data/data/com.termux/files/usr/tmp/opencode/alpine-probe`; it did not touch
the live database or the installed Termux containers.

### Critical finding: Termux `LD_PRELOAD` leaks into proot

Termux exports `LD_PRELOAD=/data/data/com.termux/files/usr/lib/libtermux-exec-ld-preload.so`.
If proot is started with that variable, the guest loader tries to load a
Termux-only library and every guest exec fails with
`execve(...): No such file or directory`. The probe succeeds only after
`env -u LD_PRELOAD`. Any capsule launcher must explicitly drop `LD_PRELOAD`
(and must not bind the Termux prefix into the guest). This is a real
correctness and isolation requirement, not a cosmetic detail.

A second measured requirement: the guest loader needs `/apex` and `/system`
bound on Android 16; without them proot reports the loader as missing. The
working minimal invocation is:

```sh
env -u LD_PRELOAD proot \
  --kill-on-exit --link2symlink --sysvipc -L --change-id=0:0 \
  --rootfs=. --cwd=/ \
  --bind=/dev --bind=/proc --bind=/sys \
  --bind=/apex --bind=/system \
  /bin/sh -c '...'
```

`--rootfs=.` is used from inside the extracted rootfs directory, matching
proot-distro's own pattern and avoiding a name that another process could
re-point between validation and exec.

## 2. Options

| Option | APK growth | First-run network | Real Linux | Compatibility | Risk |
|---|---|---|---|---|---|
| **A. Bundle Alpine minirootfs + proot + libs** | ~4.2 MB compressed | none | Yes (musl/busybox, `apk`) | Add `bash`, `python3`, `nodejs` with `apk` on demand | GPLv2 notice for proot; Alpine package licenses |
| B. Download Debian rootfs on demand | ~0.3 MB | ~70–150 MB compressed (estimate; 609 MB installed) | Yes (glibc) | Matches the existing Debian setup | Download UX, SHA-256 pinning, mirror availability, storage |
| C. Reuse Termux `proot-distro` | 0 | none | Yes | Best on Termux | Not standalone; fails the owner's core requirement |
| D. Ship a full Debian rootfs in the APK | 70–150 MB+ | none | Yes | Best | Large APK, slow install, license surface |

## 3. Recommendation

**Option A.** It is the only option that is genuinely standalone, small, and
verifiable now:

1. Add `android/app/src/main/assets/linux/proot` (254 KB),
   `libtalloc.so.2`, `libandroid-shmem.so`, the Alpine minirootfs tarball
   (3.8 MB), the GPLv2 text, and a source-offer file to the runtime bundle.
2. On first launch, `RuntimeInstaller` extracts the rootfs into
   `files/home/linux/alpine` (survives runtime upgrades because `home` is
   preserved). Proot and its libraries go to `files/root/bin` and
   `files/root/lib`, which the existing provisioner already marks executable.
3. Extend the existing `EnvironmentManager` with a `capsule` provider instead
   of adding a second environment manager. It reports the real distro from
   `/etc/os-release` and the real `proot` path; it never claims Linux when the
   rootfs is absent.
4. Add an optional human-only PTY argv: when the user chooses the Alpine
   session, the PTY runs the proot command above with `/bin/sh -l`; the
   workspace is bound into the guest at `/workspace`. The model still has no
   PTY action.
5. Keep Debian-on-demand (Option B) as a later enhancement for users who need
   glibc; do not bundle two rootfs images.

### GPL / license obligations for Option A

- proot is GPLv2. Ship the full license text, the exact source URL and version
  (`termux/proot` 5.1.107.102), and a written offer to provide the source.
  No modification to proot is planned.
- Alpine's minirootfs contains packages under their own licenses. Ship
  `/etc/apk/world`, `/lib/apk/db/installed` and the package license metadata
  inside the image; do not strip `/usr/share/licenses`.
- The XGPT repository itself stays under its current license; bundling GPLv2
  proot as a separate executable does not relicense the Python/TypeScript
  code, but the distribution must include the GPL notices.

### Security position

- proot is **not** a security boundary. It provides path virtualization and a
  rootfs, not kernel isolation. The capsule must keep the existing approval,
  policy and auth boundaries; the Linux shell is a human tool, not a new
  privilege path.
- Drop `LD_PRELOAD`, `LD_LIBRARY_PATH` inherited from Termux, and every secret
  variable before exec; bind only `/dev`, `/proc`, `/sys`, `/apex`, `/system`
  and the workspace.
- Do not expose the proot command to the model until a policy-gated action is
  designed, reviewed and tested.

## 4. What is still missing before implementation

- Owner approval of Option A (GPLv2 distribution and ~4.2 MB APK growth).
- A decision on whether the first Alpine image includes `bash` and `python3`
  (recommended: ship only busybox; install on demand so the APK stays small).
- APK rebuild and install approval (N.10) after the code lands.

No rootfs, proot binary, or license file has been added to the repository yet.

## 5. Feasibility correction — `targetSdk 34` blocks exec from app data

Measured on 2026-12-06, after the owner approved Option A. This section
supersedes §3.

### The rule

- `android/app/build.gradle.kts:12` and
  `android/app/src/main/AndroidManifest.xml:10` set `targetSdk = 34`.
- AOSP `system/sepolicy/private/app_neverallows.te` (master) contains:

  ```te
  neverallow {
    all_untrusted_apps
    -untrusted_app_25
    -untrusted_app_27
    -runas_app
  } { app_data_file privapp_data_file }:file execute_no_trans;
  ```

  Decoded from
  `https://android.googlesource.com/platform/system/sepolicy/+/refs/heads/master/private/app_neverallows.te?format=TEXT`
  (lines 69–73).
- On this device Termux runs as `u:r:untrusted_app_27` (`id` output:
  `context=u:r:untrusted_app_27:s0:...`). `untrusted_app_27` is one of the
  three exempt domains. XGPT at `targetSdk 34` runs as a 29+ untrusted-app
  domain and is **not** exempt.
- `/storage/emulated/0` is mounted `noexec`
  (`/proc/mounts`: `fuse rw,lazytime,nosuid,nodev,noexec,...`).
  `/dev/shm` does not exist. `/data/local/tmp` is `shell:shell` mode `0771`
  and is not writable by the app UID.

### Consequence

Extracting the Alpine rootfs into `files/home/linux/alpine` and letting
proot `execve` `/bin/sh` from there will fail with `EACCES` on this device,
even though the same proot + Alpine combination works in Termux. The
approved Option A as written cannot be implemented at `targetSdk 34`.
The existing capsule shell (`/bin/sh` from `/system`) is allowed because it
is a `system_file`, not an app-data file.

### Honest options

| Option | Real Linux | targetSdk | APK growth | Cost / risk |
|---|---|---|---|---|
| A1. Lower `targetSdk` to 27 | Yes (native proot) | 27 | ~4.2 MB | Opts out of Android 10+ security and compatibility behavior; not recommended; needs explicit approval |
| A2. QEMU user-mode + proot | Yes (real Alpine userland, emulated) | 34 | ~10–20 MB | Slower (TCG); needs a static `qemu-aarch64` and a measured probe; complex |
| A3. QEMU system VM | Yes (real kernel) | 34 | 60 MB+ | Slow, battery-heavy, large; serial/VNC UI |
| A4. Termux / proot-distro only | Yes, but not standalone | 34 | 0 | Fails the standalone requirement |
| A5. Android system shell only | No | 34 | 0 | Current capsule behavior; must never be labeled Linux |

### Recommendation

Do not weaken `targetSdk` silently. First probe A2 in the approved temp
directory: Termux packages `qemu-user-aarch64` 11.1.4, and the Alpine
minirootfs is already downloaded and SHA-256 verified. The probe must prove
that `proot + qemu-aarch64` can run `/bin/sh`, `apk`, and a real command
without exec'ing guest files from app data. If A2 is viable, it is the only
standalone path that keeps `targetSdk 34`. If not, keep A4/A5 and label the
capability honestly as "Android shell" or "Termux Linux", never as a
capsule-owned Linux.

Measured A2 package facts (downloaded to the approved temp directory, not
installed): the Termux `qemu-aarch64` binary is 4.4 MB and dynamically needs
`glib`, `gnutls`, `libdw`, `libpixman` and `libandroid-shmem`;
`qemu-common` is 21 MB. A static `qemu-aarch64` build (or a bundled library
set) is therefore preferable for the APK. QEMU loads guest binaries as data,
so it does not hit the `execute_no_trans` rule; the open question is whether
`proot + qemu-aarch64` runs Alpine's `sh` and `apk` correctly and at
acceptable speed.

No rootfs, proot binary, or license file has been added to the repository.

### Measured A2 probe — 2026-12-06

All artifacts were downloaded into the approved temp directory and were
**not installed** into Termux or the capsule:

- Termux `qemu-user-aarch64` 11.1.4 and `qemu-common` 11.1.4, plus the
  dynamic dependencies (`glib`, `gnutls`, `libdw`, `libpixman`,
  `libandroid-shmem`, `argp`, `libelf`, and related libraries), were
  extracted into `qemu-probe/root/`.
- `qemu-aarch64 --version` → `qemu-aarch64 version 11.1.4`, `RC=0`.
- `qemu-aarch64 -L rootfs rootfs/bin/busybox sh -c 'echo $((6*7))'` →
  `42`, `RC=0`. The Alpine 3.22.2 minirootfs (SHA-256 verified) therefore
  runs under QEMU user-mode, and QEMU loads the guest ELF as data rather
  than `execve`-ing it.
- `proot -q <qemu-aarch64> -r rootfs /bin/busybox ...` →
  `execve("/bin/busybox"): No such file or directory`, `RC=1`. Proot does
  not substitute QEMU for a same-architecture guest; it still tries a
  native `execve`, which is exactly the operation the capsule cannot do.
- Native `proot -r rootfs /bin/busybox` works **only** because this probe
  runs inside Termux's `u:r:untrusted_app_27` domain. The capsule at
  `targetSdk 34` runs in `untrusted_app_29+`, so that result does not
  transfer.
- Alpine's absolute applet symlinks (`/bin/cat -> /bin/busybox`) also break
  under proot (`cat: not found`), so even a native-proot design would need
  a rootfs symlink fixup.

**Conclusion:** A2 as designed (proot + QEMU user-mode) is **not viable**
without a new mechanism that makes QEMU emulate every guest `execve` while
preserving the rootfs path view. A3 (QEMU system VM) is the remaining
capsule-owned Linux option that keeps `targetSdk 34`; A4 and A5 are the
honest fallbacks. No `targetSdk` change and no APK install were performed.
