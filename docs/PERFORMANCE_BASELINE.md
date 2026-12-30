# Thorium — Performance Baseline (STEP 1/2)

**Repo:** `ziyyhhk/thorium` @ `b03d50761d3834a4131615027503c191d90f14c6` (`main`, M160 Stable)
**Status: EVERY number in this document is NOT TESTED.** No Chromium checkout, build, or
artifact exists in this fork yet (0 releases, 0 Actions runs at audit time), so no baseline
measurement could be taken in STEP 1. This file is the measurement protocol that STEP 2 must
execute before any optimization is merged. No number here is invented, estimated, or a PASS.

## 1. Why there is no baseline yet

This repository is not a Chromium checkout. It is Thorium's overlay + patch series targeting
Chromium tag `160.0.8195.84` (`version.py`). A baseline requires the full pipeline on an
adequate machine (see §2): shallow Chromium sync (~tens of GB, Chromium requires ≥100 GB free
disk), `setup.py`, `gn gen`, and a multi-hour official/ThinLTO/PGO build. Standard GitHub-hosted
runners (4 CPU / 16 GB / 14 GB SSD, 6 h/job) cannot do this — see `docs/OPTIMIZATION_REPORT.md`
§5 and `docs/ARCHITECTURE_AUDIT.md`. Until a self-hosted/adequate remote runner exists, all
rows in §4 stay **NOT TESTED**.

## 2. Prerequisite baseline build (once, pinned)

On the build host (self-hosted Linux ≥150 GB free disk, ≥32 GB RAM recommended):

```shell
python3 version.py --download   # shallow fetch of pinned tag 160.0.8195.84 + gclient sync + hooks + sysroots
python3 setup.py                # overlays + ordered patch series
mkdir -p "$CR_DIR/out/thorium" && cp args.gn "$CR_DIR/out/thorium/args.gn"
cd "$CR_DIR" && gn gen out/thorium
python3 build.py --expect-os linux --expect-cpu x64   # thorium -> stable_deb -> stable_rpm
```

Record with the build: git commit SHA, `args.gn` SHA-256, Chromium revision, runner/CPU model
+ flags (`check_simd.py --args-file`), kernel, GPU + driver, RAM, disk free before/after sync,
CPU governor, AC/battery state. `df`/`du` after fetch, sync, hooks, sysroots, and build —
these replace every currently-unknown size/time figure with measurements.

## 3. Measurement protocol (fixed conditions for every scenario)

Fresh profile per scenario. Network isolated with fixed local test pages (deterministic).
Extensions OFF for the vanilla baseline; uBlock Origin ON recorded as a separate scenario
(it is preinstalled on new profiles by `preinstall-ublock-origin.patch` and is hypothesis #1
in `docs/ARCHITECTURE_AUDIT.md` §6). CPU governor `performance` for CPU tests; a separate
balanced-governor run for battery. Screen brightness/AC fixed. Report median of ≥5 runs for
startup; never best-of. Report per-process figures (browser / renderer / GPU / network),
never a single summed number.

| Area | Scenarios | Method |
|---|---|---|
| RAM | idle (60 s settle); 1/5/10/20/30 local tabs; local video playback (HW decode verified in `chrome://media-internals`); Speedometer workload; 10 s after closing tabs; 2 h tab-churn soak (leak slope) | Linux: process-tree PSS from `/proc/<pid>/smaps_rollup` @ 1 Hz. Windows: Working Set/PSS via PerfMon/Process Explorer. Cross-check `chrome://memory-internals`, Perfetto `memlog` |
| CPU | idle; normal browsing; video; JS workload; background | `perf stat` (cycles/IPC/cache misses) + process-tree %CPU; Perfetto for wakeups/timers; `powertop --dump` idle wakeups. Windows: WPR/WPA, `powercfg /energy` |
| GPU | GPU-process PSS; frame times; WebGL scene; video HW vs SW decode | Perfetto compositor pipeline + rAF page (median/p95 frame time, dropped frames); `intel_gpu_top`/`nvidia-smi` where available; Windows GPU engine % |
| Startup | cold (state page-cache state honestly); warm (5-run median); time-to-window; time-to-responsive; time-to-interactive | CDP `Page.loadEventFired` + input responsiveness; `--trace-startup` Perfetto trace |
| Battery | idle 5 min; browsing script 10 min; video 10 min; background-closed 5 min | RAPL `energy_uj` delta (`/sys/class/powercap/intel-rapl:0`) where exposed, else `powertop` estimate labeled as estimate. Windows: ETW energy counters / `powercfg`. ALSO verify: browser process actually exits on window close (background mode is off by default) |

Automation candidates for CI wiring (`benchmark.yml`, design in `docs/OPTIMIZATION_REPORT.md` §6):
Speedometer 3 / MotionMark headless (via `thorium_shell` where possible), a checked-in
local-page tab-count suite, and the startup/RSS probes above. Environment label (host, CPU,
RAM, governor, build SHA, args SHA) is mandatory on every result; a number without one is a
failed benchmark.

## 4. Baseline results

All **NOT TESTED** until §2 has produced a binary and §3 has run. Fill, never estimate:

| Scenario | RAM (PSS, per process) | CPU | GPU / frame time | Startup | Power | Verdict |
|---|---|---|---|---|---|---|
| Idle | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| 5 tabs | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| 10 tabs | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| 20 tabs | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| 30 tabs | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| Video playback | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| Heavy JS | NOT TESTED | NOT TESTED | NOT TESTED | — | NOT TESTED | NOT TESTED |
| Tabs closed (retention) | NOT TESTED | — | — | — | — | NOT TESTED |
| 2 h soak (growth) | NOT TESTED | NOT TESTED | — | — | NOT TESTED | NOT TESTED |
| Cold startup | — | — | — | NOT TESTED | — | NOT TESTED |
| Warm startup | — | — | — | NOT TESTED | — | NOT TESTED |
| Binary size / build time | NOT TESTED | NOT TESTED | — | — | — | NOT TESTED |

## 5. Regression protocol (applies to every later optimization)

Re-run this exact suite on the same machine against the pinned baseline binary. Report a
delta table (RAM/CPU/GPU/startup/battery/binary size/build time/compatibility) with the §2
environment block. Any scenario not run = **NOT TESTED**, never PASS. If RAM improves while
CPU worsens substantially (or vice versa), investigate the tradeoff before merging. Keep a
record of failed experiments alongside successful ones.

## 6. First A/B experiments queued (after baseline exists)

1. Preinstalled uBlock Origin: enabled vs disabled vs absent (RAM/CPU per navigation).
2. `-O2` vs `-O3` and ThinLTO on/off (code size, icache, startup page-in).
3. `thorium_x86_profile`: `avx` (default) vs `avx2_fma` vs `sse4_2` (compat + speed).
4. `pak_src` streaming pack vs current (fixture time/RSS, byte-identical output gate) —
   see `docs/RUST_MIGRATION_CANDIDATES.md` §5.

*Evidence: `version.py`, `args.gn`, `docs/BUILDING.md`, `build.py`, `check_simd.py`,
`other/thorium-build-config-and-simd.patch` at commit `b03d50761d3834a4131615027503c191d90f14c6`.*
