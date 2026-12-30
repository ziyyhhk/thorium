# Cutting a Thorium PAK tools release

This document describes how the `release-pak` workflow
(`.github/workflows/release-pak.yml`) works, how to cut a release, what the
release contains, and what is not tested. It applies to the
`release/pak-v1.0.0-rc1` branch and later release branches cut from
`rust/pak-streaming-optimization`.

## What this pipeline is (and is not)

The pipeline builds, tests, and releases the Thorium PAK packaging CLI tool
(`chrome-pak-customizer`) from `pak_src/` in this repository. The tool is a
standalone command-line program that packs and unpacks Chromium `.pak`
resource files. It is the only artifact this pipeline produces.

This pipeline does **not** build the Thorium browser. No Chromium binary, no
installer, and no browser artifact is created, tested, or published. A full
Chromium build does not fit on standard GitHub-hosted runners (about 14 GB of
disk where a Chromium build needs well over 100 GB), and no self-hosted runner
for browser compilation is wired into this pipeline.

The release tag scheme (`pak-v*`) is independent of the crate version in
`pak_src/Cargo.toml` (`chrome-pak-customizer` is at 3.0.0). Do not infer the
tool's crate version from the tag.

## Triggers

The workflow runs in exactly two situations:

1. A tag matching `pak-v*` is pushed. This is the normal, expected path.
2. `workflow_dispatch` is used with a `tag` input. The input must match
   `pak-v<alnum>[alnum._-]*` (validated in the release job). If the tag does
   not exist yet, `gh release create` creates it at the commit the workflow
   was dispatched at (the selected ref tip); if it already exists, the
   existing tag is used unchanged.

Everything else about the run is identical in both cases.

## How to cut a release

1. Verify the release candidate is green. On the release branch, the
   `rust-pak-optimization` workflow should be green at the branch tip
   (the byte-identical harness must report all fixtures equal). For
   `release/pak-v1.0.0-rc1`, the branch is cut from
   `rust/pak-streaming-optimization` at `ea415638c6f84159a3246280db139d04121ad8d2`.
2. Open and land the release PR for the release branch. Do not tag before
   the release contents (workflow, docs) are reviewed and merged.
3. Push the tag at the intended commit:

   ```sh
   git tag pak-v1.0.0-rc1 <commit>
   git push origin pak-v1.0.0-rc1
   ```

4. The `release-pak` workflow starts on the tag push. It builds all five
   binaries, runs the test gate, computes checksums, and only then creates
   the release.
5. Watch the run:

   ```sh
   gh run list --workflow release-pak.yml --limit 5
   gh run watch
   ```

6. If any build or gate fails, the `release` job is skipped and no release is
   created. Fix the cause on the branch, delete the tag (`git push origin
   :refs/tags/pak-v1.0.0-rc1`), re-create it at the fixed commit, and push it
   again. Do not reuse a tag that was already published to point at a
   different commit; cut a new tag instead (for example `pak-v1.0.0-rc2`).

To rehearse without publishing, use `workflow_dispatch` from the Actions tab
on the release branch and leave `tag` at its default (`pak-v1.0.0-rc1`) only
if that tag does not exist yet; otherwise pick an unused `pak-v*` tag. Note
that dispatch with a non-existent tag will create the tag as a side effect of
the release step succeeding.

## Jobs and gates

| Job | Runner | What it does |
| --- | --- | --- |
| `linux-x64` | ubuntu-24.04 | Builds (x86_64-unknown-linux-gnu), runs `cargo test --locked`, rebuilds the original implementation (`thorium-optimization` @ `b915d118f12b2efb565d1959bb68382d37049cdd`, sparse checkout of `pak_src`), runs the byte-identical harness (`pak_src/benchmarks/benchmark_pack.py`) and uploads `benchmark-results` plus the `pak-linux-x86_64` artifact. |
| `linux-x86_64-musl` | ubuntu-24.04 | Builds `x86_64-unknown-linux-musl` (static) after `sudo apt-get install musl-tools`; smoke-checks `-v` and `file` output. |
| `windows-x64` | windows-2022 | Builds (x86_64-pc-windows-msvc, static CRT via `.cargo/config.toml`) and runs `cargo test --locked`; smoke-checks `-v`. |
| `macos` | macos-latest (Apple silicon) | Builds `aarch64-apple-darwin` natively and `x86_64-apple-darwin` cross via `rustup target add`; smoke-checks the arm64 binary only. |
| `checksums` | ubuntu-24.04 | Downloads all five platform artifacts and writes `SHA256SUMS.txt`. |
| `release` | ubuntu-24.04 | Needs all of the above. Re-verifies checksums, writes release notes, and runs `gh release create`. This is the only job with `contents: write` permission. |

Gates before the release job can run: both Linux/macOS/Windows build jobs must
succeed, the byte-identical harness on the Ubuntu job must exit zero, and the
checksum verification must pass in the `release` job itself. If any gate
fails, no release is created.

The musl job relies on passwordless `sudo` being available on
GitHub-hosted `ubuntu-24.04` runners (the same pattern `build-pak-binaries.yml`
uses in this repository). The `file`/`sudo` dependency is deliberate: the
static binary is a release artifact, so the job fails loudly rather than
shipping without it. If a future runner image drops passwordless sudo, this
job will fail; treat that as a blocked release, not as a cue to mark the job
optional.

The x86_64 macOS build is a cross-build from the arm64 runner. All
dependencies are pure Rust and the macOS SDK linker is universal, so this is
expected to work, but the Intel binary is build-verified only; it is never
executed in CI.

## Artifacts

| Name (release file) | Platform | Kind |
| --- | --- | --- |
| `pak-linux-x86_64` | Linux x86_64 (glibc) | dynamically linked ELF |
| `pak-linux-x86_64-musl` | Linux x86_64 (musl) | static ELF |
| `pak-windows-x86_64.exe` | Windows x86_64 (MSVC, static CRT) | unsigned PE |
| `pak-macos-aarch64` | macOS Apple silicon | Mach-O |
| `pak-macos-x86_64` | macOS Intel | Mach-O, cross-built, build-verified only |
| `SHA256SUMS.txt` | all | SHA-256 manifest |

CI artifacts use the same names with the `pak-<os>-<arch>` prefix; the
checksums artifact is `pak-checksums` and the benchmark report artifact is
`benchmark-results` (benchmark artifacts are intentionally outside the
`pak-*` glob so release downloads contain only release payloads).

## Verification instructions

Download the binaries and `SHA256SUMS.txt` from the release page, then:

```sh
sha256sum --check --strict SHA256SUMS.txt
```

On macOS use `shasum -a 256` if `sha256sum` is not installed, and verify
manually against the manifest lines. On Windows, compare
`Get-FileHash <file> -Algorithm SHA256` against the manifest. The manifest
lists files by their release file names (`pak-linux-x86_64`, and so on), in
the same directory as where `sha256sum --check` is run.

Platform smoke checks after download:

```sh
./pak-linux-x86_64 -v        # prints: Pak v3.0.0
./pak-linux-x86_64-musl -v   # prints: Pak v3.0.0 (static, any glibc-less Linux x86_64)
./pak-macos-aarch64 -v       # prints: Pak v3.0.0 (Apple silicon)
```

```powershell
.\pak-windows-x86_64.exe -v  # prints: Pak v3.0.0
```

## Benchmark summary (reference run)

The figures below come from `rust-pak-optimization` run 52688447784 at branch
tip `ea415638c6f84159a3246280db139d04121ad8d2`
(<https://github.com/ziyyhhk/thorium/actions/runs/52688447784>, conclusion
success; the benchmark report artifact of that run is
`rust-pak-optimization-ea415638c6f84159a3246280db139d04121ad8d2`). They are
Linux x86_64 numbers from GitHub
runners, 5 runs per fixture, median headline statistic, alternating
original/optimized execution order, base seed 20261230:

- large fixture (16 MiB, 3 files): median wall 0.01169s -> 0.00679s (-42%),
  peak RSS 18,997,248 -> 2,482,176 bytes (-87%), throughput
  1.44e9 -> 2.47e9 bytes/s.
- many-small fixture (320 files): median wall 0.00191s -> 0.00228s (+19%
  regression; known; the reopen-syscall cost was mitigated by handle reuse
  but not eliminated).
- medium fixture: 0.00160s -> 0.00157s (within noise).
- small, brotli, and the unusual-* fixtures: within a few percent
  (run-to-run noise).
- Correctness: byte-identical pack output and unpacked trees on all 8
  generated fixtures (pak versions 4 and 5); harness overall status pass.

Benchmark numbers change slightly on every run; the release workflow
regenerates them on its Ubuntu job and uploads them as the
`benchmark-results` artifact. Do not quote these figures as guarantees for
other hardware.

## What is not tested

- Full Chromium browser build: NOT TESTED. These binaries are the standalone
  PAK CLI only. Release notes state this explicitly.
- Allocation counts: NOT TESTED (not measurable at the CLI level; reported as
  null in benchmark JSON).
- `pak-macos-x86_64`: build-verified only; execution NOT TESTED (no Intel
  macOS runner; Rosetta availability not guaranteed).
- Windows binary: build and unit tests run in CI; GUI, installer, and
  code signing are NOT TESTED (binary is unsigned).
- musl static binary: smoke-tested on Linux x86_64 only; other architectures
  and kernels NOT TESTED.
- Correctness coverage is limited to the 8 generated fixtures; real-world
  `.pak` files beyond those fixtures are NOT TESTED. The unpack path was not
  modified but is exercised through the unpack byte-comparison.
- Other platforms (Linux ARM, 32-bit x86, Windows/macOS ARM beyond the
  macos-latest runner) are NOT TESTED and not shipped.
- Benchmark figures are Linux x86_64 only; other platforms are not
  benchmarked by this pipeline.

## Provenance and links

- Optimization branch: `rust/pak-streaming-optimization`
  (commits `6b4dd6f99f1b762ac2a21f1044277dbc1c15860c`,
  `e760e125b25d4806e1df38211c1f1bda5751ce9a`,
  `139ba0c5838161d686bd087b9a01f8a5871ce49a`,
  `ea415638c6f84159a3246280db139d04121ad8d2`).
- Original (baseline) branch: `thorium-optimization` @
  `b915d118f12b2efb565d1959bb68382d37049cdd`.
- Pull request: <https://github.com/ziyyhhk/thorium/pull/1>.
- Release branch: `release/pak-v1.0.0-rc1`
  (<https://github.com/ziyyhhk/thorium/tree/release/pak-v1.0.0-rc1>).
- All third-party actions are pinned to full-length commit SHAs. The
  `contents: write` permission is granted to the `release` job only; every
  other job runs with `contents: read`. The only secret used is the
  automatically provided `GITHUB_TOKEN`.

## Registration caveat

Fork workflows only appear after the fork has Actions enabled and the
workflow file is present on the default branch or the dispatched ref.
`rust-pak-optimization` registered successfully on this fork (verified
2026-12-30: the workflow is listed by the API and its runs are green), so
`release-pak.yml` should register the same way once pushed. If the
`release-pak` workflow does not appear after the tag is pushed, check
Settings -> Actions on the repository and confirm the workflow file exists on
the tagged commit.
