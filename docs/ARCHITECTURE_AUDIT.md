# Thorium Architecture & Performance Audit — Subagent 1 (STEP 1 investigation)

**Scope:** Sections 1, 3, 4, 5–11 of the project prompt. Investigation only; no files in the fork were modified, no clone was made, no benchmarks were run.
**Method:** GitHub API only (`gh api repos/ziyyhhk/thorium/...`, raw contents, recursive tree). All values below are quoted from files at the pinned commit; anything not measured is labeled **NOT TESTED**.

## 0. Repository identity (verified via API at audit time)

| Fact | Evidence |
|---|---|
| Repo | `ziyyhhk/thorium`, fork of `gz83/thorium`, default branch `main`, BSD-3-Clause |
| Latest commit | `b03d50761d3834a4131615027503c191d90f14c6` — "M160 Stable: Fix Android NTP restoration, extension toolbar alignment and build errors" (2026-12-30) |
| Size | API `size` = 437397 KB (~437 MB) |
| Tree | 1487 entries, `truncated: false` |
| Fork releases / Actions runs | `gh release list` → empty; recent Actions runs list → empty at audit time (**NOT TESTED** beyond this query — fork publishes nothing here yet) |

## 1. Repository structure (recursive tree, 1487 entries)

Top level (file counts): `other/` 576, `src/` 343, `logos/` 340, `infra/` 70, `docs/` 42, `pak_src/` 36, `arm/` 24, `patch_scripts/` 23, `.github/` 12, plus root files: `args.gn`, `win_args.gn`, `build.py`, `setup.py`, `trunk.py`, `version.py`, `chromium_sync.py`, `check_simd.py`, `clean.py`, `create_dmg.py`, `get_repo.py`, `reset_depot_tools.py`, `gclient`, `.gitmodules`, `README.md`.

Extensions: `.diff` 363, `.patch` 168 (531 patch files total), `.png` 315, `.svg` 85, `.icon` 71, `.md` 50, `.gn` 35, `.py` 35, `.rs` 14 (all in `pak_src/`).

| Path | Role (verified) |
|---|---|
| `src/` | **Overlay tree, NOT a submodule** (tree type `040000`). 343 entries, overwhelmingly branding: icons/vector-icons (`chrome/app/vector_icons`, `components/vector_icons`, `ui/`), theme images, a neterror sound (`components/neterror/resources/sounds/perpetuum_factory_2.mp3`, 1.26 MB), `src/content/shell/app/` shell icon, and prebuilt Widevine CDM binaries under `src/third_party/widevine/cdm/{linux/x64,mac/{arm64,x64},win/{arm64,x64,x86},chromeos/{arm64,x64}}` (e.g. linux/x64 `libwidevinecdm.so` 21,681,344 bytes). `setup.py` copies components `("chrome","components","content","third_party","ui")` over the Chromium tree. There is **no Thorium-authored C++ browser code in `src/`** — all code changes arrive as patches in `other/`. |
| `.gitmodules` | Exactly one submodule: `infra/upgrader` → `https://github.com/hezhizheng/thorium-win-upgrade`, pinned commit `fed81f5fb887cebd25f34b6b9b31e7b29dafe44c` (tree mode `160000`). Windows updater component; not a Chromium source submodule. |
| `other/` | Patch library: ~160 top-level `.patch` files + per-profile dirs (`SSE2/`, `SSE3/`, `SSE4.1/`, `SSE4.2/`, `AVX2/`, `AVX512/`, `Mac/`, `CrOS/`) each with `*_args.gn`, and `other/rework-windows/` = 371 files **not referenced by the active series** (see §4). |
| `patch_scripts/` | `series/series` (203 lines, 168 active patch entries, see §4) + `series/{apply_series,audit_rework,refresh_rework_states,refresh_series,rework}.py`; `grd_rebase/` string/resource rebasing tools (`branding.py`, `grit_messages.py`, `sync_grd_strings.py`, etc.). Build-time Python only. |
| `infra/` | `paths.py` (shared path resolution), `build_llvm.py`, `build_tools.py`, `DEBUG/` (7 diagnostic `*_args.gn` + `build_debug.py` + `Thorium_Debug_Shell.sh`), `APPIMAGE/` (pkg2appimage config), `portable/` (launchers + `portable.py`), `tools/` (`package_tools.py`, Thorium Shell/Tools ZIP packaging), `macos/` (smoke test, DMG packaging), `woa/` (Windows-on-ARM smoke tests), `upgrader/` (submodule), `resource_aliases.{py,json}`, `DEV_CMDLINE_FLAGS.txt`. |
| `pak_src/` | Standalone Rust utility `chrome-pak-customizer` v3.0.0 (see §5). `.cargo/config.toml`, `Cargo.toml/lock`, `build.py`, prebuilt `binaries/{pak,pak-win,pak_arm64}` + `SHA256SUMS`. |
| `arm/` | `android/{arm32,arm64,x86,x64,debug,chromium_x64_release}_args.gn`, `raspi/{raspi_args.gn,widevine_fixup.py}`, `win_ARM_args.gn`. |
| `docs/` | `PATCHES.md` (307 lines, inventory mirroring the series), `ABOUT_GN_ARGS.md`, `ABOUT_RELEASES.md`, `BUILDING{,_MAC,_WIN,_WIN_CROSS}.md`, `TH24.md`, `container-tabs.md`, `CMDLINE_FLAGS_LIST.md`, `FAQ.md`, `REBASING.md`, `NETERROR.md`. |
| `.github/workflows/` (5) | `build-pak-binaries.yml` (ubuntu-24.04/windows-2022, builds **only pak_src**), `generate-macos-app-icon.yml`, `macos-smoke-test.yml`, `package-macos-dmg.yml`, `woa-smoke-test.yml`. **No workflow builds the full Chromium browser** (Linux `.deb` or Windows installer) in this fork — consistent with README stating Windows/macOS/Android/Raspi binaries live in separate upstream repos (`Thorium-Win`, `Thorium-MacOS`, `Thorium-Android`, `Thorium-Raspi`, `ThoriumOS`, `thorium-legacy`, `Thorium-WOA`). |

### Build pipeline (from `docs/BUILDING.md`, `version.py`, `setup.py`, `build.py`)

1. `version.py` / `trunk.py` → `chromium_sync.py`: checkout Chromium tag (see §2) from `chromium.googlesource.com/chromium/src.git`, `gclient sync --no-history` for shallow checkouts, hooks, Linux sysroots (amd64+arm64).
2. `setup.py`: copies `src/` overlays + installs `pak_src/binaries/pak{,_arm64}` + applies `patch_scripts/series/series` in order with apply-roots/conditions. **setup.py does not install `args.gn`** (`docs/BUILDING.md`: "setup does not install that file") — the developer copies a profile `args.gn` into `out/<dir>/` and runs `gn gen` themselves.
3. `build.py`: validates `args.gn`+`build.ninja` exist in the out dir, then `autoninja -C <out>` with per-OS default phases — Linux: `thorium` → `chrome/installer/linux:stable_deb` → `:stable_rpm`; Windows: `thorium_installer`; macOS: `thorium` → `chrome/installer/mac:mac`; Android: `chrome_public_apk`, `content_shell_apk`, `system_webview_apk`; ChromeOS: `thorium_all`. Extra targets: `thorium_shell`, `thorium_tools` (packed by `infra/tools/package_tools.py`).

## 2. Chromium version targeted

- **`version.py`: `THORIUM_VERSION = "160.0.8195.84"`** — the single pinned Chromium tag; `trunk.py` imports it (`--download` defaults to it, otherwise trunk syncs `main`, `DEFAULT_TRUNK_REVISION = "main"`).
- Repo-root **`gclient`** file: solution `src` from `chromium.googlesource.com/chromium/src.git`, `custom_vars: { checkout_pgo_profiles: True }`, `target_os = ["linux","win","android","chromeos"]`.
- README/commit agree: M160 Stable. No `chrome/VERSION` exists in this repo (that file lives in the Chromium checkout this repo patches) — **UNVERIFIED from this repo alone** by design; the version contract is the tag above.

## 3. Existing optimizations — exact values (all verified in config/patch source)

### 3.1 Release GN args: `args.gn` (Linux x64, 70 assignments) vs `win_args.gn` (Windows x64, 67)

Identical core in both unless noted:

```
thorium_x86_profile = "avx"          # both; see SIMD variants below
is_official_build   = true
is_debug            = false
dcheck_always_on    = false
is_clang            = true
use_lld             = true
is_component_build  = false          # monolithic distributable build
symbol_level = v8_symbol_level = blink_symbol_level = 0
enable_stripping    = true
exclude_unwind_tables = true
use_thin_lto = true
thin_lto_enable_optimizations = true
thin_lto_enable_cache = false        # reproducible, slower CI links
chrome_pgo_phase    = 2              # consume downloaded PGO profile
enable_rust         = true
optimize_webui      = true
is_cfi              = true           # LINUX ONLY (win_args.gn omits it)
use_icf             = true           # LINUX ONLY (win_args.gn omits it)
init_stack_vars_zero = true          # LINUX ONLY in args.gn
enable_precompiled_headers = false
treat_warnings_as_errors = false
disable_fieldtrial_testing_config = true
enable_reporting = false
enable_profiling = false
enable_resource_allowlist_generation = false
# V8:
v8_enable_maglev = true; v8_enable_turbofan = true
v8_enable_fast_torque = true; v8_enable_builtins_optimization = true
v8_enable_wasm_simd256_revec = true
use_v8_context_snapshot = true
# Media:
media_use_ffmpeg/libvpx = true; proprietary_codecs = true
ffmpeg_branding = "Chrome"; enable_ffmpeg_video_decoders = true
is_component_ffmpeg = false
enable_library_cdms/widevine = true; bundle_widevine_cdm = true
enable_hls_demuxer = true; rtc_use_h264/h265 = true; rtc_enable_avx2 = true
enable_vr = true
enable_platform_hevc/hevc_parser_and_hw_decoder/dolby_vision/ac3_eac3/dts/mpeg_h = true
# divergences:
use_vaapi = true                     # linux only
enable_linux_installer = true; enable_distro_version_check = false  # linux only
win_enable_cfg_guards = true; enable_iterator_debugging = false; enable_rlz = true; enable_cdm_storage_id = true  # win only
```

Profile variants (same core, different `thorium_x86_profile` / phase): `other/AVX2/{AVX2,win_AVX2}_args.gn` → `"avx2_fma"`, `chrome_pgo_phase=2`; `other/AVX512/*_args.gn` → `"avx512_skx"`, phase 2; `other/SSE2/args_SSE2.gn` (x86) → `"sse2"`, **`chrome_pgo_phase=0`**; `arm/raspi/raspi_args.gn` (arm64) → **`chrome_pgo_phase=0`**. Diagnostic sets in `infra/DEBUG/`: debug (`is_debug=true, symbol_level=2, use_thin_lto=false, phase=0`), release+DCHECK (`dcheck_always_on=true, symbol_level=1, phase=0`), release+symbols.

### 3.2 Compiler/ThinLTO/SIMD patch: `other/thorium-build-config-and-simd.patch` (752 lines, series §30)

This is the load-bearing perf patch. Verified contents:

- **New `build/config/compiler_opt.gni`**: `thorium_x86_profile` declared with default `"none"` (x86) / `"sse3"`; `is_full_optimization_build = is_official_build` by default.
- **Optimization level raised for full-opt builds**: `config("optimize")` — Linux/macOS/Android `cflags = ["-O3"]` + Rust `-Copt-level=3` (vs upstream `-O2` / Rust `-Copt-level=s`); Windows x86/x64 `/O2` + `/clang:-O3`. `config("optimize_max")` adds `-Wl,-O3` (Linux/mac/Android) / `/clang:-O3` (Win). *Tradeoff to measure, not assume:* -O3 can bloat code/icache vs -O2.
- **ThinLTO link opt raised**: `lto_opt_level = 2` (was 0) for full-opt Windows/Linux x86 builds (`/opt:lldlto=2`, `-Wl,--lto-O2`); `-Wl,--lto-CGO3` added **only** for `thorium_x86_profile == "avx512_skx"`; macOS Thorium ThinLTO import budget preserved.
- **SIMD profiles → ISA + tune + Rust flags** (both C `cflags` and Rust `-Ctarget-feature` propagated to Chromium's Rust crates):
  `sse2`→`-msse2`; `sse3`→`-msse3`; `sse4_1`→`-msse3 -mssse3 -msse4.1`, `-mtune=core2`; `sse4_2`→+`-msse4.2`, `-mtune=nehalem`; `avx`→`-mavx`, `-mtune=sandybridge`, Rust features `+sse3,+avx,+prefer-no-gather,+prefer-no-scatter`; `avx_fma`→+`-mfma`, `-mtune=piledriver`; `avx2`→`-mavx2`, `-mtune=haswell`; `avx2_fma`→+`-mfma -mf16c`, `-mtune=skylake`, Rust `-Ztune-cpu=skylake`; `avx512_skx`→+AVX-512F/CD/VL/BW/DQ, `-mtune=skylake-avx512`. ARM kept independent (`-mcpu=apple-m1` mac, `-mtune=cortex-a72` raspi). Upstream unconditional `-msse3` removed from `compiler_cpu_abi.gn` so the profile is authoritative; ChromeOS `-march` toolchains exempted. Installer/package names derive from the profile label (e.g. `AVX2-min` for `avx2`, `AVX2` for `avx2_fma`).
- **`check_simd.py`** (372 lines): CPUID+XGETBV gate, `PROFILE_REQUIREMENTS` table kept in sync with the patch; default profile `sse3`; can read `thorium_x86_profile` from an `args.gn`. Note: the shipped `other/AVX2` args select the stricter `avx2_fma` (FMA+F16C required), so "AVX2" builds will not run on AVX2-only CPUs — documented in `docs/ABOUT_RELEASES.md`.

### 3.3 PGO

`chrome_pgo_phase=2` = *consume* a downloaded profile (`0`=none, `1`=instrumentation build) per `docs/ABOUT_GN_ARGS.md`; `checkout_pgo_profiles=True` in the root `gclient` file fetches desktop/Android/V8-builtins profiles. SSE2 x86 and Raspi builds use phase 0 (no PGO) — deliberate or missing profiles is an open question (§7). **NOT TESTED:** whether the phase-2 profile actually matches M160 codegen; that requires building.

### 3.4 Rust (existing state — important for Subagent 2)

- `enable_rust = true` in every release args file, and the SIMD patch wires Thorium profile flags into Chromium Rust compilation. **This repo contains no Thorium-authored browser Rust code**: all 14 `.rs` files are `pak_src/` (standalone Cargo binary `chrome-pak-customizer` 3.0.0, edition 2021, `rust-version=1.59`, deps `ini_core`, `brotli-decompressor 5`, `memmap2 =0.5.10`; release profile `strip=true, lto=true, panic=abort`). It is built by `pak_src/build.py`/CI as a prebuilt tool and dropped into the Chromium tree by `setup.py` — it never runs inside the browser at runtime (build-time only → zero runtime RAM/CPU/battery cost except disk).
- Any in-browser Rust today is upstream Chromium's own crates from the (absent) checkout. Candidates for Subagent 2 must be evaluated against that checkout, not this repo.

## 4. Thorium-specific patches/features (active series = 168 entries, `patch_scripts/series/series`)

`docs/PATCHES.md` mirrors the series (§05–§95). Perf-relevant categorization:

- **§05 child repos/data:** FFmpeg HEVC + AC3/E-AC3 decoders, Widevine CDM support, search-engines data, zstd BMI2 fix, V8 SSE2-override removal + Linux snapshot toolchain, ANGLE lockfree (SSE2).
- **§10 media:** HEVC/H.265/MPEG2/AC3 decoding, WebRTC H.265 defaults, VAAPI/libva config, media switches. Binary-size/codec-surface cost; idle cost ≈ 0 unless invoked (hypothesis, §6).
- **§20 defaults/branding:** disables field-trial fetching, Blink feature defaults, **preinstalls uBlock Origin** (`preinstall-ublock-origin.patch`; PATCHES.md: bundles verified uBO 1.78.2 for new profiles, only that copy exempt from unverified-extension review), startup logging (**verified negligible**: `thorium-startup-logging.patch` only changes 2 `LOG(WARNING)` lines in `chrome_main_delegate.cc` + log filename — explicitly not a startup bottleneck), bookmark/UI prefs.
- **§30 build graph:** root/chrome build targets (`thorium`, `thorium_all`, `thorium_installer`, `thorium_shell`, `thorium_tools`), the SIMD/ThinLTO patch (§3.2), platform tools, XNNPACK ARM FP16.
- **§40–§50 UI restoration:** Thorium 2024 UI (optional flag), rectangular tabs, classic omnibox, FTP support, **preinstalled-enablers with defaults ON: Chrome Labs, What's New, Sharing Hub page action, first-run welcome**; disables startup infobars, default-browser prompt, AI entry points (Gemini/Glic/Compose/Lens/DevTools AI features off by default), privacy-sandbox defaults; GPC; download shelf.
- **§60–§70:** mini-installer, parallel downloading **on by default**, **background mode disabled by default** (battery-positive), DoH header reduction, keep-history/clear-on-exit flags, quiet notifications, auto-dark-mode flag, container tabs (§89, **opt-in, off by default**).
- **§80–§95:** MV2 extension support + increased DNR limits, Android extensions (opt-in), CRX install in dev mode, GDI text rendering (default off, security-relaxing), NTP search visibility. `other/rework-windows/` (371 files, Windows "REWORK" legacy series) is **not** in the active series — treat as inactive until a maintainer confirms otherwise.

**README claims vs reality:** ThinLTO/PGO/SIMD-profile claims are *true in config* (§3). README links/badges point at upstream `Alex313031/thorium`; Linux DEB/RPM packaging exists as build targets (§1) but this fork has no releases and no full-browser CI workflow, so "downloadable Thorium build" is **NOT TESTED / not true for this fork today**. README makes no quantitative performance claims — none to audit, and none should be invented.

## 5. Chromium process architecture (context for baselines; from upstream design, not re-verified in a checkout)

Browser process + per-site renderer processes (site isolation retained), GPU process, network utility process, storage/audio services as separate processes in M160. Thorium does not alter this model (no patch in the series touches process architecture; `disable-background-mode-by-default` only changes whether the browser process lingers after windows close). GPU/compositor behavior is stock Chromium + VAAPI/libva flags (§10) and ANGLE fallbacks. **All process-level numbers: NOT TESTED** (no build, no checkout).

## 6. Overhead hypotheses, ranked by expected impact (all UNMEASURED — to be confirmed by §8 plan)

1. **Preinstalled uBlock Origin on new profiles** — content scripts + DNR rule matching on every page/navigation. Likely the largest Thorium-specific steady-state RAM/CPU delta vs vanilla Chromium, and the first A/B to run (extension enabled vs disabled vs absent). High user value; optimize/measure, don't blindly remove. *Evidence: `preinstall-ublock-origin.patch`, PATCHES.md line 117.*
2. **-O3 + ThinLTO-O2 (+CGO3 on AVX-512) + AVX default profile** — may gain CPU throughput but can bloat binary/icache and hurt startup/page-in on some workloads; AVX profile also hard-excludes pre-Sandy-Bridge x64 CPUs (`check_simd.py` gate). A/B `-O2` vs `-O3`, `avx` vs `avx2_fma` vs `sse4_2`, ThinLTO on/off. *Evidence: `thorium-build-config-and-simd.patch`, `args.gn`.*
3. **Monolithic `is_component_build=false` + `symbol_level=0` + stripping** — good for install/startup file count, but one large binary to page in; mitigated by `use_v8_context_snapshot=true`, `use_icf`, `use_text_section_splitting`. Net startup effect unknown. *Evidence: `args.gn`.*
4. **Default-on extras** (What's New, Chrome Labs, Sharing Hub, first-run welcome, reader-mode DOM distiller code, parallel downloads) — mostly first-run/one-time or idle-near-zero cost; measure first-run and idle separately. Background-mode-off and AI/promo/fieldtrial/reporting disables are already battery-positive.
5. **Media/codec surface** (`enable_vr`, HEVC/Dolby/AC3/DTS parsers, bundled Widevine per platform) — disk/binary-size cost, near-zero idle cost if never invoked; do not claim idle wins from removing features users need (Netflix etc.).
6. **Build-time-only costs mistaken for runtime:** `enable_precompiled_headers=false`, `thin_lto_enable_cache=false` slow CI/link but don't affect end-user RAM/CPU. Repo bloat (`logos/` 340 files, `other/rework-windows/` 371 inactive patches, checked-in Widevine binaries) costs checkout/cache/disk, zero runtime.

Positive already-present items (keep): PGO phase 2, ThinLTO opts, `optimize_webui`, V8 Maglev/TurboFan/snapshot, `exclude_unwind_tables`, reporting/profiling/fieldtrial-fetch disabled, background-mode off.

## 7. Open questions

1. Which SIMD profile/PGO phase will this fork actually ship, given it has no releases or browser CI yet? Is `avx` (default args) the intended baseline despite excluding older x64 CPUs?
2. Why do `win_args.gn` omit `use_icf`/`is_cfi` (Linux-only) and `init_stack_vars_zero`? Intentional platform policy or drift?
3. SSE2/Raspi `chrome_pgo_phase=0`: missing/downloaded profiles unavailable, or deliberate? Can phase-2 profiles be produced for them?
4. Is `other/rework-windows/` (371 files) dead? Who owns `infra/upgrader` submodule updates?
5. Why `enable_precompiled_headers=false` and `thin_lto_enable_cache=false` — CI-time/reproducibility policy that the future `benchmark.yml`/build workflows must budget for?
6. Target hardware for battery/GPU baselines (integrated vs discrete GPU, VAAPI support) — determines whether GPU/video numbers are even collectible on the eventual self-hosted runner.

## 8. Performance baseline PLAN (STEP 3 — execution protocol; every current result = NOT TESTED)

**Why NOT TESTED now:** this audit is GitHub-API-only per constraints; there is no Chromium checkout (~100 GB+), no built binary, and no release artifact in this fork. No numbers below exist yet.

**Prerequisite build (once, on a self-hosted/remote runner — standard GH-hosted runners are not assumed sufficient for Chromium disk/RAM/time):** `version.py` → `setup.py` → copy `args.gn` → `gn gen` → `build.py --expect-os linux --expect-cpu x64` at commit `b03d507…` (or its successor). Record: commit SHA, `args.gn` hash, CPU model/flags (`check_simd.py --args-file`), kernel, GPU+driver, RAM, governor (**fixed performance governor for CPU tests; separate balanced/ACPI battery run**), AC power, display brightness fixed, network isolated with local test pages (deterministic), fresh profile per scenario, extensions off for baseline then uBO-on as separate scenario.

**RAM** (process-tree PSS via `/proc/<pid>/smaps_rollup` sampled at 1 Hz on Linux; Windows: Working Set/PSS via Performance Monitor/Process Explorer; cross-check `chrome://memory-internals` + Perfetto `memlog`): idle (60 s settle), 1/5/10/20/30 tabs of fixed local pages, local video playback (HW-decode verified in `chrome://media-internals`), Speedometer workload, RSS/PSS 10 s after closing all-but-one tab (retention/reclamation), 2 h soak with tab churn at 5 min intervals (leak slope). Report browser/renderer/GPU/network PSS separately — never a single summed fake number.

**CPU:** `perf stat` (cycles, IPC, cache misses) + process-tree `%CPU` over the same scenarios; Perfetto trace for `assistant`/background wakeups, timer counts (`powertop --dump` idle wakeups). Windows: WPR/WPA + `powercfg /energy`.

**GPU:** GPU-process PSS; frame-time distribution via Perfetto compositor pipeline + a rAF-script page (median/p95 frame time, dropped frames); WebGL aquarium-style local scene FPS; video HW vs SW decode path explicitly recorded. Linux: `intel_gpu_top`/`nvidia-smi` if available; Windows: Task Manager GPU engine %.

**Startup:** cold (first launch after reboot/empty page cache where permitted; state cache state honestly), warm (5-run median after first launch), time-to-window, time-to-responsive (CDP `Page.loadEventFired` + input responsiveness via remote debugging), time-to-interactive local page. Cross-check `--trace-startup` Perfetto trace. Report median of ≥5, never best-of.

**Battery/power:** RAPL package energy (`/sys/class/powercap/intel-rapl:0/energy_uj` delta over fixed-duration scenarios: idle 5 min, browsing script 10 min, video 10 min, background-closed 5 min) where hardware exposes it, else `powertop` estimate labeled as such; Windows via ETW energy counters / `powercfg`. Note background-mode is off by default — verify browser process actually exits on window close.

**Regression protocol (Phase 11):** every optimization branch re-runs this exact suite against the pinned baseline binary on the same machine; report delta table (RAM/CPU/GPU/startup/battery/binary size/build time) with environment block; any scenario not run = **NOT TESTED**, never PASS. Benchmarks suitable for CI scripting: Speedometer 3 / MotionMark (headless via `thorium_shell` where possible), local-page tab-count suite as a checked-in script (Subagent 3 owns `benchmark.yml` wiring).

## 9. Rust migration candidates (handoff to Subagent 2 — candidates only, no implementation here)

- Already Rust: `pak_src` (build-time tool; optimize only if build/CI time matters — zero browser-runtime effect).
- Already enabled: Chromium's GN Rust crates with Thorium SIMD/opt flags — verify crate inventory from a real checkout before proposing any new in-browser Rust.
- Most plausible Thorium-owned, measurable targets: standalone/build-time Python tools (`infra/tools/package_tools.py`, `infra/portable/portable.py`, `patch_scripts/grd_rebase/*`) if profiled hot — but these affect build time/CI cost, not browser RAM/CPU; browser-runtime Rust rewrites of Blink/V8/networking/GPU are explicitly out of scope per prompt §8.

---
*Evidence index: `args.gn`, `win_args.gn`, `version.py` (`THORIUM_VERSION`), `gclient`, `.gitmodules`, `other/thorium-build-config-and-simd.patch`, `check_simd.py`, `patch_scripts/series/series`, `docs/{PATCHES,ABOUT_GN_ARGS,ABOUT_RELEASES,BUILDING}.md`, `pak_src/Cargo.toml`, `build.py`/`setup.py`/`trunk.py`/`chromium_sync.py` headers + target phases — all at commit `b03d50761d3834a4131615027503c191d90f14c6`.*
