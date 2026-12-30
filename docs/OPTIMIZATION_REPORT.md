# Thorium — STEP 1 Initial Technical Audit & Optimization Report

**Repo:** `ziyyhhk/thorium` (fork of `gz83/thorium`) @ `b03d50761d3834a4131615027503c191d90f14c6`
**Method:** GitHub-API-only investigation by 3 subagents (architecture/performance, Rust,
CI/packaging). No clone, no modifications to `main`. **No benchmark, build, or test in this
report was executed — everything unmeasured is labeled NOT TESTED. Nothing here is a claim
of achieved speedup.**

Companion STEP 1 documents:
`docs/ARCHITECTURE_AUDIT.md` · `docs/PERFORMANCE_BASELINE.md` ·
`docs/RUST_MIGRATION_CANDIDATES.md`

## 1. What this repository actually is

- A **patch/overlay repository**, not a Chromium checkout: 1,487 tree entries (~437 MB).
  `src/` is a 343-entry branding/Widevine overlay (no Thorium C++); all code changes arrive
  as 168 active patches (`patch_scripts/series/series`, of 531 patch/diff files total).
  `.gitmodules` has exactly one submodule (`infra/upgrader`, `hezhizheng/thorium-win-upgrade`).
- Chromium target: **`160.0.8195.84`** (`version.py`; `checkout_pgo_profiles=True`).
- Pipeline: `version.py --download` (shallow pinned sync + hooks + sysroots) → `setup.py`
  (overlays + patch series) → copy profile `args.gn` → `gn gen` → `build.py`
  (Linux: `thorium` → `stable_deb` → `stable_rpm`; Windows: `thorium_installer`).
- This fork currently has **0 releases and 0 registered/workflow runs**: the 5 workflow
  files exist in-tree (`build-pak-binaries.yml`, mac icon/smoke/DMG, WOA smoke) but the API
  registers none and none builds Chromium. Resolving fork Actions registration is STEP-2
  step 0 (**NOT TESTED** beyond API queries).

## 2. Optimizations already present (verified in config; keep these)

From `args.gn`/`win_args.gn` and `other/thorium-build-config-and-simd.patch`:

- `is_official_build=true`, `is_component_build=false`, `symbol_level=0`, stripping on,
  `exclude_unwind_tables=true`, `optimize_webui=true`.
- `use_thin_lto=true` + `thin_lto_enable_optimizations=true`, raised to **ThinLTO opt-level 2**
  by Thorium's patch (**CGO3** additionally on `avx512_skx` only). Cache disabled
  (`thin_lto_enable_cache=false`).
- `chrome_pgo_phase=2` (consume downloaded PGO profiles) on x86 AVX/AVX2/AVX-512 profiles;
  Phase 0 on SSE2/Raspi (open question whether deliberate).
- Full-opt builds use **`-O3`** (Linux/mac/Android; `/clang:-O3` on Windows) instead of
  upstream `-O2`; Rust gets `-Copt-level=3` instead of `s`.
- SIMD profile system: `thorium_x86_profile` → ISA flags, `-mtune`, and Rust
  `-Ctarget-feature` propagated into Chromium's Rust crates; `check_simd.py` gates execution.
  Default `avx`; shipped `other/AVX2/*_args.gn` actually selects the stricter `avx2_fma`.
- V8: Maglev + TurboFan + fast-Torque + context snapshot on.
- Battery/privacy-positive defaults already on: background mode off, field-trial fetching,
  reporting/profiling disabled, AI/promo entry points off.

These are real and must not be "re-added". Their net effect vs upstream is **NOT TESTED**
(no binary exists yet to measure).

## 3. Ranked overhead hypotheses (UNMEASURED — to confirm against the §4 baseline)

1. **Preinstalled uBlock Origin** on new profiles — likely largest Thorium-specific
   steady-state RAM/CPU delta. First A/B (on/off/absent). Optimize/measure, don't blindly remove.
2. **-O3 + ThinLTO-O2 + AVX-default** — throughput vs code bloat/icache/startup page-in,
   plus AVX hard-excludes pre-Sandy-Bridge x64. A/B `-O2`, profiles `avx`/`avx2_fma`/`sse4_2`.
3. **Monolithic non-component binary** page-in at startup (mitigated by V8 snapshot, ICF on Linux).
4. **Default-on extras** (What's New, Chrome Labs, first-run) — mostly one-time cost.
5. **Media/codec surface** (HEVC/Dolby/AC3/DTS, Widevine) — disk/binary cost, ~zero idle cost.

Detail and evidence: `docs/ARCHITECTURE_AUDIT.md` §6. Full baseline protocol:
`docs/PERFORMANCE_BASELINE.md` (every cell currently **NOT TESTED**).

## 4. Rust verdict

- All Rust in this repo (93,743 B, exactly the Languages-API total) is one standalone crate:
  **`pak_src/`** (`chrome-pak-customizer` 3.0.0, Cargo-built, 36 tests, shipped as checked-in
  prebuilt binaries via `setup.py`). Zero FFI, zero runtime cost in the browser.
- Chromium's GN Rust (`//build/rust`, `//third_party/rust-toolchain`) exists only **after**
  syncing Chromium; Thorium already tunes its flags via the SIMD patch but adds no
  `rust_library`/`rust_executable` of its own (full 531-patch sweep **NOT TESTED**).
- **Top pick:** optimize `pak_src` internals — its pack path buffers the whole archive
  (`Vec<Vec<u8>>`, doubled in the Vec API) and brotli packing fully decompresses just to
  count size. Streaming pack from metadata lengths is isolated, byte-identical-fixture
  verifiable, and rolls back by reverting one crate. Magnitudes **NOT TESTED** — gate any
  merge on fixture time/RSS with byte-identical output.
- Rejected/deferred (with reasons): Python→Rust ports of sync/setup/packaging scripts
  (subprocess/network-bound, no bottleneck evidence), `check_simd.py` (one-shot), and any
  new in-browser GN Rust library (duplicates Chromium C++, FFI/core risk) until a profiled
  in-browser bottleneck exists. Detail: `docs/RUST_MIGRATION_CANDIDATES.md`.

## 5. CI / build / packaging verdict — the hard constraint

**Standard GitHub-hosted runners cannot build Thorium.** Official specs: 4 CPU / 16 GB RAM /
**14 GB SSD** / 6 h per job vs Chromium's own requirement of **≥100 GB free disk** and
>16 GB RAM recommended for official builds (docs.github.com runner/limits pages;
chromium.googlesource.com Linux build instructions). Larger runners (e.g. 8c/32 GB/300 GB,
$0.022/min Linux) would fit disk but GitHub restricts them to org/enterprise Team/Enterprise
plans — a personal fork's eligibility is **unverified**, likely unavailable. The 10 GB /
7-day Actions cache cannot hold a checkout + `out/`.

Therefore, honestly:

- **Linux/Windows compile jobs require a self-hosted runner** (≥150 GB disk, ≥32 GB RAM,
  owner-provided — not the storage-limited laptop) or a verified alternative remote builder.
- Standard runners remain useful for: workflow/script validation, `pak_src` builds
  (existing `build-pak-binaries.yml`), packaging from a finished `.deb`/`.exe`
  (AppImage via `infra/APPIMAGE/`, portable ZIP via `infra/portable/`), and smoke tests
  (existing macOS/WOA harnesses are the templates).
- Windows output is Chromium's **mini-installer** `.exe` (no NSIS/Inno anywhere in tree);
  signing is unaddressed — unsigned unless the owner supplies certificates.
- **Flatpak does not exist upstream**: Thorium's Linux packaging patch asserts
  `!enable_flatpak`. A Flatpak bundle must be new packaging around the DEB payload
  (appId `org.chromium.Thorium` already used by the AppImage recipe), sandbox-preserving,
  and is the highest-risk deliverable — **NOT TESTED**.

Proposed workflow design (not yet created): `linux-build.yml`, `windows-build.yml`,
`flatpak-build.yml`, `benchmark.yml`, `release.yml` (dispatch-only, environment-gated,
draft-only, scoped `contents: write` copied from `package-macos-dmg.yml` — no public release
without owner authorization), reusing all 5 existing workflows. Full design + STEP-2 order:
`docs/ARCHITECTURE_AUDIT.md` §1/§3 and the Subagent-3 investigation summary in §6 below.

## 6. STEP-2 execution order (from STEP 1 findings, cheapest proof first)

0. Owner resolves fork Actions registration in the UI; dispatch the smallest existing
   workflow (`generate-macos-app-icon.yml`) as proof. **Blocker for all CI below.**
1. `ci-validate` preflight on standard runners: actionlint/yamllint, `py_compile`,
   `--help` smokes, shellcheck (local `py_compile` already passed once — CI must redo it).
2. Dispatch existing `build-pak-binaries.yml` unchanged (end-to-end in-fork proof).
3. `linux-build.yml` preflight + disk-guard (deliberate fail-fast <150 GB) + `dry_run`.
4. First real Chromium sync on adequate hardware; measure `df`/`du`/time per phase.
5. Full Linux build → `.deb`; measure size/time/peak RAM. Then package + smoke jobs.
6. `pak_src` streaming-pack experiment on `rust/integration` branch; fixture benchmarks,
   byte-identical gate, revert if unjustified.
7. Windows native build on Windows self-hosted → mini-installer → portable ZIP; reuse
   `woa-smoke-test.yml` for ARM64. Cross-compile only as a later flagged experiment.
8. Flatpak prototype from the finished `.deb` (pin runtime from official docs then).
9. `benchmark.yml` + `PERFORMANCE_BASELINE.md` §3 suite; report-only until a baseline exists.
10. `release.yml` draft-only end-to-end on a test tag; owner publishes manually.

Branch strategy per project prompt §15 (`thorium-optimization`, `ci/*`, `rust/integration`,
`optimize/*`); this STEP-1 audit lands on `thorium-optimization`. No force-push, no
overwriting releases, no changes to upstream.

## 7. Acceptance checklist (project prompt §17) — current state

| Criterion | State |
|---|---|
| Repository investigation completed | **DONE (STEP 1)** — this report + companions |
| Existing performance baseline documented | Protocol documented; all measurements **NOT TESTED** (no build exists) |
| RAM / CPU / GPU optimization implemented + benchmarked | **NOT TESTED** — hypotheses ranked (§3), nothing implemented yet |
| Rust integration implemented where justified | Candidate selected (`pak_src`); implementation **NOT TESTED** |
| Rust components compile | Existing `pak_src` CI design verified on paper; in-fork run **NOT TESTED** |
| Startup / battery improvements measured | **NOT TESTED** |
| Chromium cleanup reviewed | Candidates flagged (`other/rework-windows/` 371 inactive files, repo bloat); nothing removed |
| Linux / DEB / Flatpak / Windows / installer builds | **NOT TESTED** — blocked on self-hosted hardware (§5) |
| Artifacts, SHA256 checksums, install/launch tests | **NOT TESTED** |
| Compatibility / security checks | **NOT TESTED** |
| Documentation updated | **DONE (STEP 1)** — this file + 3 companions |

## 8. Open questions / owner decisions needed before STEP 2

1. **Self-hosted runner hardware:** is there (or can there be) a Linux machine with
   ≥150 GB free disk + ≥32 GB RAM for compile jobs? Without it, §6 steps 4–8 cannot run
   anywhere — GitHub standard runners are proven insufficient, not assumed.
2. **Fork Actions:** workflows are enabled per API but 0 are registered. Can the owner
   confirm/enable them in the repo UI and approve a first dispatch (step 0)?
3. **Shipping profile:** default `avx` args, or `avx2_fma` (what `other/AVX2` actually
   selects)? This decides CPU compatibility floor and which PGO profile is consumed.
4. SSE2/Raspi `chrome_pgo_phase=0`: deliberate or missing profiles?
5. Why does `win_args.gn` omit `use_icf`/`is_cfi`/`init_stack_vars_zero` (Linux-only)?
6. Is `other/rework-windows/` (371 files) dead? Who owns `infra/upgrader` updates?
7. Target hardware for GPU/battery baselines (integrated vs discrete GPU, VAAPI, RAPL)?

## 9. Evidence index

Repo state, scripts, args, patches, workflows — `ziyyhhk/thorium@b03d50761d3834a4131615027503c191d90f14c6`
via GitHub API (contents/trees/actions). Runner specs/limits:
https://docs.github.com/en/actions/reference/runners/github-hosted-runners ·
https://docs.github.com/en/actions/reference/limits ·
https://docs.github.com/en/actions/reference/runners/larger-runners
Chromium requirements: https://chromium.googlesource.com/chromium/src/+/main/docs/linux/build_instructions.md
