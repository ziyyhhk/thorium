# Release builds

This document covers building Thorium release packages from this repository.
It is Linux-focused; existing packaging flows for other platforms remain in
[`BUILDING.md`](BUILDING.md), [`BUILDING_MAC.md`](BUILDING_MAC.md),
[`BUILDING_WIN.md`](BUILDING_WIN.md) and [`BUILDING_WIN_CROSS.md`](BUILDING_WIN_CROSS.md).

> ## NOT TESTED — read this first
>
> The Linux browser build workflow (`.github/workflows/build-browser-linux.yml`)
> has **never been run**. The Flatpak manifest (`flatpak/org.thoriumbrowser.Thorium.yml`)
> has **never been built**. The first execution of either is an experiment, not
> a release process. Nothing in this document should be read as a guarantee
> that any of this works. See "Honesty section" below.
>
> Standard GitHub-hosted runners **cannot** build Thorium. A pinned Chromium
> checkout plus build tree needs on the order of 100 GB of disk and more RAM
> and wall-clock time than GitHub-hosted runners provide (roughly 14 GB disk,
> 16 GB RAM, 6 h job limit). Every job here targets a self-hosted runner and
> is `workflow_dispatch`-only; nothing triggers on push or pull requests.

## Linux

### What the workflow does

`.github/workflows/build-browser-linux.yml` builds Thorium for Linux on a
self-hosted `[self-hosted, linux, x64]` runner. Steps:

1. **Preflight** — fails fast unless the workspace volume has at least
   150 GB free (`df -Pk`) and the machine reports at least 28 GB of RAM
   (`/proc/meminfo`; 32 GB recommended). Prints CPU count and `ulimit`.
2. **Checkout** — checks out this repository at the `ref` input (default
   `thorium-optimization`, the ref this workflow was authored on).
3. **Base build tools** — `apt-get update && apt-get install ...` of git,
   Python 3, packaging tools (`dpkg-dev`, `rpm`, `fakeroot`,
   `desktop-file-validate`, `imagemagick`, ...). Idempotent. Skipped entirely
   when `THORIUM_SKIP_APT=1` is set in the runner environment (use this with
   pre-baked dependency images).
4. **depot_tools** — shallow clone (or update) of
   `https://chromium.googlesource.com/chromium/tools/depot_tools.git`.
5. **Chromium sync** — `python3 version.py --download` into
   `<workspace>/chromium/src` (first run) or plain `python3 version.py`
   (when a previous run left a checkout behind). This is the repository's
   pinned sync: Chromium `160.0.8195.84`, fetched single-revision, synced
   with `gclient sync --no-history --force --reset --nohooks`, hooks run,
   Linux sysroots installed. Do not replace this with a hand-written
   `gclient sync`; `version.py` owns the pinned revision and recovery rules.
6. **Chromium build dependencies** — `./build/install-build-deps.sh --arm
   --chromeos-fonts` from the synced tree (the same invocation the
   repository's `get_repo.py` uses). Skipped when `THORIUM_SKIP_APT=1`.
7. **Thorium overlay** — `python3 setup.py` (plus `--sse2` when the `sse2`
   profile is selected). Copies the overlay, applies the patch series and
   the GRD/XTB rebase.
8. **GN configure** — copies the in-tree `args.gn` to `out/thorium/args.gn`,
   rewrites the single line `thorium_x86_profile = "..."` to the selected
   `avx` (default), `avx2_fma` or `sse2` profile, writes
   `gn-args-list.txt`, then runs `gn gen out/thorium`. There is **no**
   profile-selection environment variable in this repository; the SIMD
   profile is a GN arg, so the workflow edits the line and verifies it
   afterwards. The in-tree SSE2 template (`other/SSE2/args_SSE2.gn`)
   targets 32-bit Linux and is intentionally not used for this x64 flow.
9. **Build** — `python3 build.py --expect-os linux --expect-cpu x64`, which
   runs the repository's Linux phases: `thorium`, then
   `chrome/installer/linux:stable_deb`, then
   `chrome/installer/linux:stable_rpm`. With `build_deb`/`build_rpm` set to
   false it falls back to explicit `--target` invocations of the same names,
   or `--no-installer` when both are false. Target names were verified from
   `build.py` (`default_phases`), not from a live build.
10. **AppImage** (if `build_appimage`, default true) —
    `python3 infra/APPIMAGE/appimage.py build <deb>`. Requires `dpkg-deb`,
    `wget`, ImageMagick `convert`, `desktop-file-validate`, `file`, and
    network access: the vendored `pkg2appimage` downloads AppImage tooling
    from github.com at build time. The step hard-fails on error; it is
    never `continue-on-error`.
11. **Flatpak** (if `build_flatpak`, default false) — installs `flatpak` and
    `flatpak-builder`, configures the flathub user remote, copies the built
    DEB to `flatpak/thorium-browser.deb` and builds
    `flatpak/org.thoriumbrowser.Thorium.yml` into a local repo, then bundles
    `Thorium_Browser.flatpak`. **UNTESTED.**
12. **Upload** — DEB, RPM, AppImage and (optionally) Flatpak bundle are
    uploaded as workflow artifacts via `actions/upload-artifact` (pinned by
    commit SHA). Nothing is published to a release and nothing needs secrets.

### Self-hosted runner setup

Minimum:

- **OS**: Ubuntu 24.04 (or Debian 12) x86_64. Other glibc distributions may
  work but are unverified; `install-build-deps.sh` supports Debian-derived
  systems.
- **Disk**: ≥ 150 GB free on the volume holding the workflow workspace
  (Chromium checkout ~30–40 GB without history, build tree tens of GB more,
  plus the `out/thorium` directory; 180+ GB recommended). The preflight step
  aborts below 150 GB.
- **RAM**: 32 GB recommended; the preflight fails below 28 GB.
- **CPU**: ≥ 16 vCPUs recommended. A Thorium build is a full Chromium build;
  expect many hours on modest hardware. The job timeout is 360 minutes.
- **Privileges**: passwordless sudo (`sudo -n true` must succeed) for
  `apt-get` and `build/install-build-deps.sh`, or run as root, or pre-bake
  all dependencies into the image and export `THORIUM_SKIP_APT=1`.
- **Network**: outbound HTTPS to `chromium.googlesource.com`,
  `github.com` (depot_tools, AppImage tooling), `flathub.org` (Flatpak,
  only with `build_flatpak=true`) and `deb.debian.org`/`archive.ubuntu.com`.
- **Labels**: `self-hosted`, `linux`, `x64` (the workflow selects exactly
  these).

Registration (outline, on the runner host):

```shell
# As the user the runner service runs as:
mkdir -p ~/actions-runner && cd ~/actions-runner
# Download the latest actions runner release from
# https://github.com/actions/runner/releases (check the version there), then:
./config.sh --url https://github.com/ziyyhhk/thorium --token <one-time-token>
# Add the labels when prompted, or:
./config.sh --url https://github.com/ziyyhhk/thorium --token <token> \
  --labels self-hosted,linux,x64
sudo ./svc.sh install && sudo ./svc.sh start
```

The runner reuses its workspace between jobs. A previous Chromium checkout at
`<workspace>/chromium/src` is detected and re-synced with plain
`python3 version.py` instead of re-downloading; the build tree under
`out/thorium` is likewise reused. To force a clean rebuild, remove
`<workspace>/chromium` and `<workspace>/gn-args-list.txt` on the runner
itself (this deletes tens of GB and the next run re-downloads everything).

**ccache (optional)** — not wired in. Chromium supports `cc_wrapper =
"ccache"` as a GN arg and Thorium's pinned `args.gn` does not set it.
Enabling it is a local, untested deviation: add `cc_wrapper = "ccache"` to
`out/thorium/args.gn` after the configure step and pre-install `ccache`.
`thin_lto_enable_cache` is deliberately `false` in the pinned `args.gn`.

### Dispatch

```shell
# gh CLI, repo ziyyhhk/thorium
gh workflow run build-browser-linux.yml --repo ziyyhhk/thorium \
  --ref thorium-optimization \
  -f profile=avx -f ref=thorium-optimization \
  -f build_deb=true -f build_rpm=true -f build_appimage=true \
  -f build_flatpak=false
```

`profile` is one of `avx` (default), `avx2_fma`, `sse2`. `ref` selects the
Thorium git ref that is checked out and built (default
`thorium-optimization`). The workflow ref (`--ref`) must contain the workflow
file, i.e. it must be `ci/browser-build-linux` (or a ref containing it) until
it is merged.

### Expected outputs (artifact names)

Version fragment comes from the pinned Chromium tag `160.0.8195.84`; the SIMD
suffix from `thorium_x86_profile` (`_AVX` for `avx`, `_AVX2` for `avx2_fma`,
`_SSE2` for `sse2`; x64 packages carry no arch suffix):

- DEB: `thorium-browser_160.0.8195.84_<SIMD>.deb` (artifact
  `thorium-browser-deb-<profile>`)
- RPM: `thorium-browser_160.0.8195.84_<SIMD>.rpm` (artifact
  `thorium-browser-rpm-<profile>`)
- AppImage: `infra/APPIMAGE/out/Thorium_Browser_160.0.8195.84_<SIMD>.AppImage`
  (artifact `thorium-browser-appimage-<profile>`)
- Flatpak bundle (only with `build_flatpak=true`):
  `Thorium_Browser.flatpak` (artifact `thorium-browser-flatpak-<profile>`)

Exact filenames could not be verified against a live build; they follow the
packaging logic in `other/thorium-linux-installer-packaging.patch` and
`other/thorium-build-config-and-simd.patch`. Packages land in
`<workspace>/chromium/src/out/thorium/`.

### Flatpak: build and local test

The manifest lives in `flatpak/` next to this document. It packages the DEB
(not the git tree): the DEB payload under `/opt/chromium.org/thorium` is
unpacked into `/app/lib/thorium`, wrapped by
`/app/bin/org.thoriumbrowser.Thorium`, with a desktop file, AppStream
metainfo and the overlay's real logo (`product_logo.svg`) installed.

```shell
# From the Thorium repository root, after a DEB exists:
cp "$CR_DIR/out/thorium"/thorium-browser_*.deb flatpak/thorium-browser.deb
flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
flatpak-builder --user --force-clean --install-deps-from=flathub \
  --repo=flatpak-repo flatpak-build \
  flatpak/org.thoriumbrowser.Thorium.yml
flatpak build-bundle flatpak-repo flatpak-repo/Thorium_Browser.flatpak \
  org.thoriumbrowser.Thorium stable
flatpak install --user flatpak-repo org.thoriumbrowser.Thorium
flatpak run org.thoriumbrowser.Thorium
```

Runtime/SDK: `org.freedesktop.Platform` and `org.freedesktop.Sdk` `25.08`
(existence verified on Flathub via `flatpak remote-info`, 2026-12-30; 24.08 is
also available and can be substituted by editing `runtime-version`/`sdk-version`
in the manifest). The base runtime is a desktop runtime; no `baseapp` is used.

Sandbox note: the DEB installs a Chromium `chrome_sandbox` helper, but inside
a Flatpak the setuid sandbox is not usable as on the host. Chromium in a
Flatpak normally relies on unprivileged user namespaces (or zypak, as used by
`org.chromium.Chromium` on Flathub). This manifest does neither; if Thorium
fails to start, diagnose with `flatpak run org.thoriumbrowser.Thorium
--no-sandbox` (less safe, diagnostic only) and consider adopting zypak.
Untested.

Icons: the DEB ships no hicolor icons, so the manifest installs the real
overlay artwork `src/chrome/app/theme/chromium/product_logo.svg` as the
scalable app icon. The build must run from a full Thorium checkout for the
relative path in the manifest to resolve. No artwork was created for this
package.

### Honesty section

- **NOT TESTED**: `.github/workflows/build-browser-linux.yml` has never run.
  First dispatch is an experiment. Failure modes to expect: self-hosted
  runner label mismatch, sudo assumptions, disk exhaustion, Chromium hook
  failures, `install-build-deps.sh` flag drift, AppImage network tooling,
  and a multi-hour build exceeding 360 minutes.
- **NOT TESTED**: `flatpak/org.thoriumbrowser.Thorium.yml` has never been
  built or run. `ar`/`tar` unpacking of `data.tar.zst`/`data.tar.xz` depends
  on the SDK providing those tools; the desktop file and metainfo are
  unvalidated against a real desktop; finish-args are a minimal browser
  guess; the sandbox question above is unresolved.
- **Unverifiable without a full Chromium sync**: exact GN target names for
  the installer phases (mitigated: they are taken from `build.py`, which is
  in-tree), the exact produced filenames, whether `install-build-deps.sh
  --arm --chromeos-fonts` completes on the runner image, and whether the
  pinned args.gn builds cleanly with today's Chromium hooks.
- **Do not** change this workflow to trigger on push/PR, do not move it to
  GitHub-hosted runners, and do not publish its artifacts to a release
  without a human verifying them.
