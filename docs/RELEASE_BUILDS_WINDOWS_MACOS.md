# Release builds on self-hosted Windows and macOS runners

This document describes how to run the
[`build-browser-windows.yml`](../.github/workflows/build-browser-windows.yml)
and
[`build-browser-macos.yml`](../.github/workflows/build-browser-macos.yml)
workflows on self-hosted runners, and how to turn their artifacts into a
release. Both workflows are `workflow_dispatch` only and must never run on
push or pull request events: a full Thorium build takes hours and needs far
more disk, memory, and wall-clock time than GitHub-hosted runners provide.

Nothing in this document has been executed. Both workflows are untested.
The first run of each workflow on a freshly provisioned runner is an
experiment, not a release step. See the [NOT TESTED](#not-tested) section.

## Why self-hosted runners are mandatory

Thorium is overlaid on a pinned Chromium checkout (`version.py` pins
Chromium `160.0.8195.84`). A shallow (`--no-history`) Chromium checkout plus
its dependencies and build output needs on the order of 100 GB of disk and
more than 16 GB of RAM, and the build itself regularly exceeds the 6 hour
limit of GitHub-hosted jobs. Standard GitHub-hosted runners (about 14 GB of
disk on the Windows and macOS images) cannot build Thorium. Both workflows
therefore target self-hosted runners and declare `timeout-minutes: 360`
(6 hours) as an upper bound, which may still be insufficient on slow
hardware.

## Windows runner setup

### Hardware and OS

- A 64-bit Windows machine supported by Chromium 160.0.8195.84.
- At least 150 GB of free disk on the drive hosting both the Chromium
  checkout (`C:\src\chromium\src`) and the runner workspace.
- At least 28 GB of physical RAM. More is better; linking is memory-hungry.
- An NTFS checkout path. Do not use exFAT, network shares, or paths with
  problematic characters.
- A fast, reliable network connection: the shallow Chromium fetch is tens of
  gigabytes either way, and `gclient runhooks` downloads additional
  toolchains and PGO profiles.

### Toolchain

- Visual Studio 2022 (17.x) or Visual Studio 2026 (18.x) with the "Desktop
  development with C++" workload. The repository's
  [`other/depot-tools-package-vs2022.patch`](../other/depot-tools-package-vs2022.patch)
  packages the VS-provided toolchain and sets
  `EXPECTED_SDK_VERSION = "10.0.26100.0"`, which is in-tree evidence that
  Windows SDK 10.0.26100.0 is the expected SDK for this branch. The exact
  minimum VS/SDK pair required by Chromium 160.0.8195.84 is not documented in
  this repository; Chromium's Windows build instructions remain
  authoritative. The workflow preflight fails if `vswhere.exe` finds neither
  a 17.x nor an 18.x Visual Studio, or if
  `C:\Program Files (x86)\Windows Kits\10\Include\10.0.26100.0` is missing.
- Git for Windows on `PATH`.
- Python 3.11 or newer. The workflow uses `actions/setup-python` to provide
  `python`; the repository scripts (`version.py`, `setup.py`, `build.py`)
  require Python 3.11+ and are normally invoked as `py -3.11 ...` on Windows.
- 7-Zip (`7z.exe`) on `PATH` or in `C:\Program Files\7-Zip` (or the x86
  equivalent). `infra/portable/portable.py` needs it to extract the mini
  installer when producing the portable ZIP.
- Approximately 2 hours of wall-clock time for the initial sync plus build on
  a fast machine; slower machines need more.

### Runner registration

1. Signing in as a dedicated service account is strongly recommended. Create
   a local or domain account such as `svc-ghrunner`, grant it "Log on as a
   service", and give it modify access to `C:\src` (or the configured
   `CR_DIR`) and to the runner work directory. Do not use a personal admin
   account.
2. In the repository, go to Settings -> Actions -> Runners -> New self-hosted
   runner, Windows, x64. Download and unpack the runner, then configure it:

   ```powershell
   .\config.cmd --url https://github.com/ziyyhhk/thorium --token <token> --labels self-hosted,windows,x64 --name thorium-win-01 --work C:\actions-work
   ```

   The runner must carry the labels `self-hosted`, `windows`, and `x64`;
   the workflow selects on exactly those.
3. Install it as a Windows service so it survives reboots:

   ```powershell
   .\svc.cmd install svc-ghrunner
   .\svc.cmd start
   ```

4. Disable sleep and hibernation on the machine, and make sure Windows
   Update does not force a reboot during the build window.
5. Because this repository is public, treat the runner as exposed to any
   workflow that maintainers approve. This workflow is `workflow_dispatch`
   only and `permissions: contents: read`, which limits abuse to people who
   can already trigger it, but the safest posture is a runner group that only
   this repository can access, or a runner attached to a private mirror that
   receives pushes from this repository. Do not build untrusted refs on it.

### What the workflow does

1. Preflight: free disk per fixed drive hosting the workspace and
   `C:\src\chromium\src` (at least 150 GB) via `Get-CimInstance
   Win32_LogicalDisk`, and physical RAM (at least 28 GB) via
   `Get-CimInstance Win32_ComputerSystem`. It fails fast with a clear
   message otherwise.
2. Verifies Visual Studio 2022 or 2026 via `vswhere.exe` and the presence of
   Windows SDK 10.0.26100.0.
3. Checks out the requested `ref` (default `thorium-optimization`) with
   `persist-credentials: false`.
4. Locates `C:\src\depot_tools` or clones it from
   `chromium.googlesource.com/chromium/tools/depot_tools.git`. An existing
   depot_tools is used as-is and is never updated by the workflow.
5. Runs `python version.py --download`, which performs a shallow
   (single-revision) fetch of Chromium tag `160.0.8195.84` and then,
   internally via `chromium_sync.py`, runs
   `gclient sync --no-history --force --reset --nohooks --delete_unversioned_trees`
   followed by `gclient runhooks`.
6. Runs `python setup.py` (or `python setup.py --sse2` when the `sse2`
   profile is selected).
7. Copies the profile's GN args over `out\thorium\args.gn`:
   `avx` uses `win_args.gn`, `avx2_fma` uses `other/AVX2/win_AVX2_args.gn`,
   `sse2` uses `other/SSE2/win32_SSE2_args.gn` (win32 x86 target), and
   `avx512_skx` uses `other/AVX512/win_AVX512_args.gn`. The SIMD profile is
   selected purely by the `thorium_x86_profile` assignment in those files;
   nothing else patches the build for the profile.
8. `gn gen out\thorium`.
9. `autoninja -C out\thorium thorium thorium_installer`. These target names
   come from `build.py` (the Windows default phase builds `thorium_installer`;
   `--no-installer` builds `thorium`) and from docs/BUILDING_WIN.md. They have
   not been verified against the pinned tree by CI; if the step fails, the
   error message says so and points at `gn ls out\thorium`.
10. Collects every `*mini_installer*.exe` (excluding `*uncompressed*`) under
    `out\thorium`, builds a portable ZIP with `infra/portable/portable.py`
    (7-Zip required), writes `SHA256SUMS.txt`, and uploads the result as a
    workflow artifact named `thorium-windows-<profile>`.

### Signing

The installer is unsigned. There is no code-signing certificate configured
anywhere in this repository or workflow. Windows SmartScreen will flag the
mini installer and the portable `THORIUM.BAT` launcher until an artifact
accrues enough reputation, or until the project signs releases with an
OV/EV certificate from a CA. Until then, release notes must tell users that
SmartScreen will warn and that they can choose "More info" -> "Run anyway"
only after verifying the published SHA-256 checksum. Never ask users to
disable SmartScreen or antivirus outright.

## macOS runner setup

### Hardware and OS

- An Intel or Apple Silicon Mac supported by Chromium 160.0.8195.84.
- At least 150 GB of free disk on the volume holding both the home directory
  and `/` (APFS). Use `df -k` to check.
- At least 28 GB of physical RAM, checked via `sysctl -n hw.memsize`.
- A fast network connection; the shallow Chromium fetch and the macOS PGO
  profile downloads performed by the Chromium hooks are large.

### Toolchain

- Xcode (not only the Command Line Tools) with the `xcode-select` symlink
  pointing at it, and the macOS SDK that Chromium 160 requires. This
  repository does not pin the Xcode or SDK version; Chromium's macOS build
  instructions are authoritative. The workflow only verifies that
  `xcodebuild -version` succeeds, prints the selected SDK via `xcrun
  --sdk macosx --show-sdk-version`, prints `sw_vers` and `uname -m`, and
  fails if `xcodebuild` is missing.
- Git on `PATH`.
- Python 3.11 or newer (provided by `actions/setup-python`).
- Rosetta 2 is required only when building the `x64` target on an Apple
  Silicon host. Install it with `softwareupdate --install-rosetta
  --agree-to-license`. The workflow checks for it in that configuration and
  fails early otherwise.
- CocoaPods is not used by the Chromium browser build. The Chromium
  documentation mentions CocoaPods for some configurations, so the workflow
  warns (but does not fail) when `pod` is absent. If a Chromium hook ever
  asks for it, run `sudo gem install cocoapods`.
- Command Line Tools alone are not enough for a full browser build; install
  full Xcode and accept its license (`sudo xcodebuild -license accept`).

### Runner registration

1. Create a dedicated account (for example `_ghrunner` or a standard user
   `gh-runner`) rather than building in your personal account.
2. Register the runner with the labels `self-hosted` and `macos`:

   ```bash
   ./config.sh --url https://github.com/ziyyhhk/thorium --token <token> --labels self-hosted,macos --name thorium-mac-01 --work _work
   ```

3. Install and start the runner service:

   ```bash
   ./svc.sh install
   ./svc.sh start
   ```

4. Disable sleep on the host (`sudo pmset -a sleep 0`) and make sure App
   Nap/Power Nap will not pause the build.
5. The same public-repository caveats as Windows apply: restrict the runner
   group to this repository, and treat it as able to run only what maintainers
   can dispatch.

### What the workflow does

1. Preflight: free disk via `df -k` on both `$HOME` and `/` (at least 150 GB
   each) and physical RAM via `sysctl -n hw.memsize` (at least 28 GB).
2. Verifies Xcode via `xcodebuild -version`, prints `xcode-select -p`,
   `sw_vers`, `uname -m`, and the macOS SDK version. Checks Rosetta 2 when
   an `x64` build is requested on Apple Silicon. Warns if CocoaPods is
   missing.
3. Checks out the requested `ref` (default `thorium-optimization`) with
   `persist-credentials: false`.
4. Locates `~/depot_tools` or clones it. An existing checkout is used as-is.
5. Runs `python version.py --download`, which shallow-fetches Chromium tag
   `160.0.8195.84` and runs
   `gclient sync --no-history --force --reset --nohooks --delete_unversioned_trees`
   followed by `gclient runhooks`. The hooks download the Intel and Apple
   Silicon PGO profiles because the repository's `.gclient` template sets
   `checkout_pgo_profiles: True`.
6. Runs `python setup.py`.
7. Copies the architecture's GN args over `out/thorium/args.gn`: `arm64`
   uses `other/Mac/mac_ARM_args.gn`; `x64` uses `other/Mac/mac_args.gn`
   (which selects `thorium_x86_profile = "avx2_fma"` for Intel).
8. `gn gen out/thorium`.
9. `autoninja -C out/thorium thorium`, guarded: on failure the step exits
   non-zero and prints that the target name has not been verified by CI and
   that `gn ls out/thorium` lists the real targets. The repository-verified
   alternative is `python3 build.py --expect-os mac --expect-cpu <arch>`.
   After the build, the step verifies that `out/thorium/Thorium.app` exists.
10. Verifies `chrome/installer/mac/pkg-dmg` in the Chromium checkout, or
    fetches the pinned copy for tag `160.0.8195.84` from
    `chromium.googlesource.com` exactly as `.github/workflows/package-macos-dmg.yml`
    does (without modifying that workflow). Checks the perl shebang.
11. Runs `python3 create_dmg.py --chromium-src "$CR_DIR" --thorium-root "$GITHUB_WORKSPACE"`
    with up to three attempts, then `hdiutil verify` and
    `codesign --verify --deep --strict` on the ad-hoc signed bundle.
12. Renames the DMG to `Thorium_MacOS_ARM64.dmg` or `Thorium_MacOS_x64.dmg`,
    writes `.sha256`, a `*.package-info.txt` provenance file, and
    `SHA256SUMS.txt`, and uploads the result as a workflow artifact named
    `thorium-macos-<arch>`.

### Signing and notarization

The DMG is ad-hoc signed only (`codesign --sign -`, applied by
`create_dmg.py`). There is no Apple Developer ID certificate and there is no
notarization in this repository or in these workflows. Consequences users
must be told about, honestly:

- Gatekeeper will refuse to open the app on first launch. The user must
  right-click (or Control-click) the app in Finder, choose Open, and confirm
  "Open" in the dialog. A double-click will not work on a fresh system.
- Alternatively, users can remove the quarantine attribute after verifying
  the SHA-256 checksum:

  ```bash
  xattr -d com.apple.quarantine /Applications/Thorium.app
  ```

- Release notes must state that the DMG is unsigned and unnotarized, and
  must link the checksum file so users can verify integrity before bypassing
  Gatekeeper.
- A properly signed and notarized build requires an Apple Developer Program
  membership and a hardened-runtime signing pipeline; none of that exists
  here. Do not claim otherwise.

## Release checklist

1. Confirm `version.py` pins the intended Chromium version and that
   `THORIUM_VERSION` in both workflows matches it.
2. Tag the exact commit to release:

   ```bash
   git tag -a 160.0.8195.84-thorium1 -m "Thorium 160.0.8195.84"
   git push origin 160.0.8195.84-thorium1
   ```

3. Trigger both workflows from the Actions tab (or via `gh workflow run`),
   selecting the tag as `ref`:

   ```bash
   gh workflow run build-browser-windows.yml --ref thorium-optimization -f ref=160.0.8195.84-thorium1 -f profile=avx
   gh workflow run build-browser-macos.yml --ref thorium-optimization -f ref=160.0.8195.84-thorium1 -f arch=arm64
   ```

4. Wait for both runs. Download the artifacts:

   ```bash
   gh run download <run-id-windows> --name thorium-windows-avx --dir dist-win
   gh run download <run-id-macos> --name thorium-macos-arm64 --dir dist-mac
   ```

5. Verify checksums against the published `SHA256SUMS.txt` files:

   ```bash
   (cd dist-win && sha256sum --check SHA256SUMS.txt)
   (cd dist-mac && shasum -a 256 --check SHA256SUMS.txt)
   ```

6. Draft the release with the checksums and notes that describe the
   unsigned/unnotarized status honestly:

   ```bash
   gh release create 160.0.8195.84-thorium1 \
     dist-win/* dist-mac/* \
     --title "Thorium 160.0.8195.84" \
     --notes-file RELEASE_NOTES.md \
     --draft
   ```

7. Inspect the draft, then publish: `gh release edit 160.0.8195.84-thorium1 --draft=false`.
8. If the Windows SmartScreen or macOS Gatekeeper guidance changes, update
   this document and the release notes template.

The full release process for the project also includes `SHA256SUMS` for the
other platforms and the update feeds; those are out of scope here.

## NOT TESTED

- Neither workflow has ever been run, in whole or in part. Every command
  line in them is unverified against a real runner.
- No Chromium sync, `gn gen`, or `autoninja` invocation for this branch has
  been executed by CI. Toolchain requirements (Visual Studio 2026 support,
  exact SDK) are inferred from in-tree patches, not from Chromium's M160
  documentation, which was not re-fetched for this document.
- The macOS DMG path reuses `create_dmg.py`, which is documented and used by
  the existing `package-macos-dmg.yml` workflow, but the combination
  "build on the same machine, then package" has never been exercised.
- Disk (150 GB) and RAM (28 GB) thresholds are engineering estimates from
  the size of a shallow Chromium checkout plus build output; actual usage
  may be higher. The 6 hour `timeout-minutes` may be too short on slower
  hardware.
- The profile-to-GN-args mapping for Windows (`avx`, `avx2_fma`, `sse2`,
  `avx512_skx`) comes from the in-tree `other/` directories and `win_args.gn`;
  only `avx` has effectively been used upstream for release builds.
- `infra/portable/portable.py` supports Windows installers, but whether the
  produced `*mini_installer*.exe` names allow the `--profile` label to match
  the installer filename (the script errors out on mismatch) has not been
  verified for these builds.
- The macOS `thorium` autoninja target name is taken from `build.py` and
  docs/BUILDING_MAC.md, not from a successful run. If it is wrong, the
  guarded step fails and says so.
- Standard GitHub-hosted runners cannot build Thorium. Any attempt to move
  these jobs to hosted runners will fail on disk space long before it fails
  on anything else.
