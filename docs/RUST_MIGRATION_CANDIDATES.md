# Thorium — Subagent 2 (Rust & Browser Optimization) — STEP 1 Investigation Report

**Repo:** `ziyyhhk/thorium` · **Branch:** `main` · **Commit verified via gh API:** `b03d50761d3834a4131615027503c191d90f14c6`
("M160 Stable: Fix Android NTP restoration, extension toolbar alignment and build errors", 2026-12-30)
**Languages API:** Python 544,917 B · **Rust 93,743 B** · PowerShell 67,691 B · JavaScript 27,195 B · Shell 22,565 B · Batchfile 4,453 B · HTML 4,099 B
**Method:** GitHub API only (`gh api` contents/raw + recursive tree). No clone. Nothing modified.
**Benchmark status:** No code was built or run in this investigation. Every performance magnitude below is
**NOT TESTED**; only code-level facts (buffering, copies, decompression) are asserted, with file evidence.

---

## 1. Existing Rust inventory — ALL of it is `pak_src/`

Recursive tree (`git/trees/main?recursive=1`, 1,487 entries, `truncated: false`) contains exactly
**14 `.rs` files totalling 93,743 bytes — byte-for-byte the Languages-API Rust total**. There is no
other Rust source anywhere in this repo. No `BUILD.gn` (0), no `.gni` (0), no other `Cargo.toml`.

| Path | Bytes | Role (from source/docs read via raw API) |
|---|---|---|
| `pak_src/src/main.rs` | 4,868 | CLI entry: `pack`/`unpack`/`-v`/`-h`/`-c` (Chromium ASCII art); exit codes 0/1/2 |
| `pak_src/src/pak_args.rs` | 7,952 | Argument parsing (`PakArgs`, `PakCommand`); 12 `#[test]`s |
| `pak_src/src/pak_brotli.rs` | 769 | `brotli_calculate_decompressed_size()` — full decompress into a counting sink |
| `pak_src/src/pak_def.rs` | 7,390 | `#[repr(C)]` PAK entry/alias/header structs; unaligned reads/writes; checked arithmetic helpers |
| `pak_src/src/pak_error.rs` | 2,530 | `PakError` enum |
| `pak_src/src/pak_file.rs` | 2,065 | `pak_parse_files()` — slice PAK buffer into per-resource views |
| `pak_src/src/pak_file_io.rs` | 4,857 | `pak_write_file()` (unpack write), `pak_read_files()` (pack read-all) |
| `pak_src/src/pak_file_type.rs` | 4,503 | Magic-byte file-type table (17 entries), Chromium-Brotli detection |
| `pak_src/src/pak_format.rs` | 4,810 | PAK v4/v5/Edge-v5 format detection; 3 `#[test]`s |
| `pak_src/src/pak_header.rs` | 10,918 | V4/V5 header parse/serialize (trait `PakHeader`) |
| `pak_src/src/pak_index.rs` | 25,664 | `pak_index.ini` parse/generate (`ini_core`), entry/alias model; 12 `#[test]`s |
| `pak_src/src/pak_mmap.rs` | 1,208 | Read-only mmap wrapper over `memmap2` (unix/windows); unsupported elsewhere |
| `pak_src/src/pak_pack.rs` | 8,126 | Pack index+files → `.pak` (path→`BufWriter`, plus in-memory `Vec` variant); 2 `#[test]`s |
| `pak_src/src/pak_unpack.rs` | 8,083 | Unpack `.pak` → files + `pak_index.ini` (mmap or buffered read); 4 `#[test]`s |

**36 `#[test]` functions** total (inline `#[cfg(test)]` modules in `pak_args`, `pak_def`, `pak_file_io`,
`pak_format`, `pak_index`, `pak_pack`, `pak_unpack`), plus byte-for-byte round-trip integration checks
(see §5).

### What it does
`pak_src/README.md` + `README.chromium`: vendored fork of upstream `myfreeer/chrome-pak-customizer`
3.x (pinned rev `f8cd974…`, MIT), locally modified for Thorium's CLI (version command, ASCII art,
coloured output, pack statistics). Unpacks/repacks Chromium **PAK v4/v5** resource archives,
including Brotli-compressed resources and the Edge v5 resource-ID variant. Format compatibility is
milestone-independent.

### How it is built — standalone Cargo, NOT GN
- `pak_src/Cargo.toml`: package `chrome-pak-customizer` 3.0.0, edition 2021, **MSRV rustc 1.59**;
  release profile `strip=true, lto=true, panic="abort"`.
  Deps (locked in `Cargo.lock`): `ini_core 0.2.0`, `brotli-decompressor 5`, `memmap2 =0.5.10`,
  unix-only `libc =0.2.147` (pinned to keep MSRV).
- `pak_src/.cargo/config.toml`: windows-msvc only → `-C target-feature=+crt-static`.
- `pak_src/build.py` (21,523 B Python): `cargo build/test --locked --release --target <triple>`,
  SHA-256, ELF/PE arch verification, atomic publish under a lock dir, round-trip fixtures.
  Supported targets: `x86_64/aarch64-unknown-linux-musl`, `x86_64/i686-pc-windows-msvc`,
  `x86_64/aarch64-apple-darwin` (+ GNU linux for local test only; musl avoids glibc-version deps).
- CI: `.github/workflows/build-pak-binaries.yml` pins **rustup Rust 1.85.0** (`RUST_VERSION`),
  builds all four shipped targets, byte-identical v4 round-trip per binary, uploads artifact
  (never auto-commits). This is a *separate* toolchain from Chromium's (see §2).

### Who consumes it
Checked-in prebuilts in `pak_src/binaries/` (`pak` 698,584 B, `pak_arm64` 620,160 B,
`pak-win/pak_mingw32.exe` 474,624 B, `pak-win/pak_mingw64.exe` 516,608 B, + `SHA256SUMS`,
`pack.bat`/`unpack.bat` drag-and-drop wrappers):
- `setup.py:54-56,199,236` — copies `pak`/`pak_arm64` → Chromium `out/thorium/pak`, and
  `pak-win/` helpers → output dir; copies `pak_src/{README.chromium,LICENSE,OWNERS}` →
  Chromium `third_party/pak/` for license metadata (not a GN build input).
- `infra/tools/package_tools.py:353-385,458` — Tools-ZIP packaging; verifies prebuilts against
  `SHA256SUMS` + ELF arch before inclusion; omits PAK where no native prebuilt exists
  (win-ARM64, linux-x86, macOS).
- End users via the shipped Tools ZIP / `out/thorium/pak`. **Nothing in the browser binary links
  this crate; there is no FFI surface at all** (process/argv/filesystem boundary only).

### Code-level observations relevant to optimization (magnitudes NOT TESTED)
1. **Pack holds the whole archive in RAM, twice over in the Vec API.** `pak_read_files()`
   (`pak_file_io.rs`) reads *every* resource into `Vec<Vec<u8>>` (`PakFileContent`); the CLI path
   then streams that to a `BufWriter` (`pak_pack.rs: pak_pack_write`), while
   `pak_pack_index_vec()` additionally allocates the full output `Vec<u8>`. Offsets could be
   computed from `fs::metadata` lengths and files streamed one-by-one — peak RSS would drop from
   O(archive) to O(largest resource). *Hypothesis, needs fixture benchmark.*
2. **Brotli pack re-derives size by fully decompressing and discarding the output.**
   `brotli_calculate_decompressed_size()` (`pak_brotli.rs`) runs `BrotliDecompress` into a
   counting `Write` sink; the compressed bytes themselves are then copied verbatim
   (`pak_file_io.rs`). The Chromium 8-byte header stores decompressed size, which the on-disk
   `.br` resources don't carry — so this CPU cost is structural in the current format flow,
   not obviously removable without changing `pak_index.ini` (compat risk). *NOT TESTED.*
3. **Unpack already has a zero-copy read path** (`-m` mmap via `pak_mmap.rs`, slices into the map
   in `pak_unpack_buf`); default path `fs::read`s the whole archive. Writes are per-file
   `fs::write` — syscall-bound; parallelising the loop is possible in principle (independent
   files) but expected gain is small and *NOT TESTED*.
4. **Unsafe is narrow and documented:** unaligned `repr(C)` header field access
   (`pak_def.rs`, `pak_header.rs`), two `from_utf8_unchecked` sites justified by `ini_core`
   usage (`pak_index.rs:283,494`), and the `memmap2::Mmap::map` call (`pak_mmap.rs`, with a
   caller contract comment). No `extern` FFI; no global mutable state observed
   (`PAK_FILE_TYPES` is a static const table) — the crate is single-shot CLI anyway.

---

## 2. Relation to a full Chromium checkout — Rust/GN integration exists ONLY post-sync

**Verdict: This repo is NOT a Chromium checkout. Chromium's GN Rust infrastructure
(`//build/rust/*`, `//third_party/rust-toolchain`, `//tools/rust`, vendored crates) is absent
here and appears only after `chromium_sync.py` + `gclient sync` fetch Chromium into a sibling
tree. Thorium adds no `rust_library`/`rust_executable` target of its own anywhere inspected.**

Evidence:
- Tree contains **0 `BUILD.gn`, 0 `.gni`**; `src/` overlay (343 entries) is **assets only** —
  icons/images/Widevine binaries, zero source files. C++ changes live exclusively as patches:
  `other/*.patch` (~180) + `other/rework-windows/patches/*.diff` (358 entries) +
  `patch_scripts/series/`, applied onto the Chromium tree by `setup.py`
  (`apply_patch_series` → `patch_scripts/series/apply_series.py`).
- `setup.py:506` hard-requires the sibling checkout: `require_file(chromium_src / "BUILD.gn", …)`;
  it then copies `src/{chrome,components,content,third_party,ui}` overlays over it.
- `gclient` template points at `https://chromium.googlesource.com/chromium/src.git`
  (`managed: False`); `chromium_sync.py:389-403,466-480` runs
  `gclient sync (--no-history | --with_branch_heads --with_tags) --force --reset --nohooks
  --delete_unversioned_trees` + `gclient runhooks` — i.e. deps, hooks and
  `third_party/rust-toolchain` arrive from Chromium's DEPS, pinned by `version.py`
  (`THORIUM_VERSION = "160.0.8195.84"`, checkout of tag `160.0.8195.84`;
  `other/rework-windows/README.md:101-105` notes M160's pinned Rust revision
  `b8794ab3b96cbe1cd0698ecec35b7ffcedc9e995-1`).
- `.gitmodules` contains only `infra/upgrader` — no Chromium submodule trickery.
- Patches prove the post-sync Chromium Rust machinery exists and Thorium already touches it:
  - `other/thorium-build-config-and-simd.patch` rewrites Rust flags in Chromium build config
    (`-Crelocation-model=pic`, `-Awarnings`, release `-Copt-level=3` instead of `s`,
    `thorium_x86_isa_rustflags` / `-Ctarget-feature=+sse3,+avx,+avx2,…`,
    `-Ztune-cpu=…` per x86 profile) — applied to the synced tree only.
  - `other/rework-windows/patches/357-rust01.diff` + `358-rust02.diff` patch files **inside
    Chromium's packaged Rust stdlib** (`third_party/rust-toolchain/lib/rustlib/src/rust/library/…`,
    Windows legacy-OS compat: backtrace/dbghelp, fs, hostname, sync primitives).
  - `other/rework-windows/repairs/windows-rust-stdlib.diff` patches Chromium's
    `build/rust/cargo_crate.gni` `cargo_crate` template to redirect std/windows_link crate
    roots to a staged `//third_party/thorium_legacy_rust/library/` tree (Windows x86/x64,
    non-prebuilt stdlib) — hard proof `//build/rust` GN templates exist in the synced tree.
- **No Thorium-authored GN Rust target found:** all 35 `*.gn` files in-repo are `args.gn`
  variants (§3); a scan of rust/build/toolchain-named patches + all `repairs/*.diff` found no
  patch introducing `rust_library`/`rust_executable`/`cargo_crate` targets for Thorium code.
  *Scope honesty:* `gh search code` returned 0 hits even for `enable_rust` (known present —
  index unreliable here), and the 531-patch corpus was scanned by name/category, not exhaustively.
  A full-corpus `rust_library` sweep is **NOT TESTED**; direct tree+contents evidence above is
  the basis for the verdict.

---

## 3. GN args audit (`enable_rust` and friends)

All 35 `*.gn` files fetched and grepped. Result: the **only** Rust-related arg anywhere is
`enable_rust = true`. No `rust_sysroot_absolute`, no `third_party/rust` path overrides.

- **32/35 set `enable_rust = true`:** `args.gn`, `win_args.gn`, `arm/android/{arm32,arm64,debug}_args.gn`,
  `arm/raspi/raspi_args.gn`, `arm/win_ARM_args.gn`, all 6 `infra/DEBUG/*`, `other/AVX2/*`,
  `other/AVX512/*`, `other/CrOS/cros_args.gn`, `other/Mac/*`, `other/SSE2|SSE3|SSE4.1|SSE4.2/*`.
- **3 omit it** (inherit Chromium default): `arm/android/chromium_x64_release_args.gn`,
  `arm/android/x64_args.gn`, `arm/android/x86_args.gn`.
- `enable_rust = true` enables Chromium's own Rust components/toolchain in the synced tree;
  it does **not** compile `pak_src` (standalone Cargo) nor add any Thorium Rust library.
  Thorium's SIMD `rustflags` tuning (§2) is layered on via patch, gated on
  `thorium_x86_profile` (default `"avx"` in both root arg files).

---

## 4. Ranked candidates

Scoring: (a) isolation, (b) measurable-bottleneck evidence, (c) FFI surface (5 = none),
(d) rollback ease. 5 = best. Magnitudes are **NOT TESTED** everywhere — (b) scores *code-level
evidence that a bottleneck-shaped cost exists and is observable with fixtures*, not a speedup claim.

| # | Candidate | (a) | (b) | (c) | (d) | Verdict |
|---|---|---|---|---|---|---|
| 1 | **`pak_src` internal optimization** (streaming pack, brotli path) + keep Cargo shipping route; optional GN `rust_executable` experiment | 5 | 3 | 5 | 5 | **TOP PICK** (§5) |
| 2 | `patch_scripts/grd_rebase/sync_grd_strings.py` (+ `resource_validation.py`) Python→Rust build-time tool | 3 | 1 | 5 | 3 | Defer until profiled; runs once per setup, git-apply-bound; XML semantics + 5 sibling modules + 2.8 MB TSV configs = high port risk, no measured need |
| 3 | `chromium_sync.py` / `trunk.py` / `version.py` / `setup.py` → Rust | 2 | 1 | 4 | 2 | **Reject for now** — pure git/gclient/subprocess orchestration; cost is network/disk/depot_tools, Rust port buys ~nothing and risks the sync path everything depends on |
| 4 | `infra/tools/package_tools.py`, `infra/portable/portable.py`, `pak_src/build.py` → Rust | 3 | 1 | 5 | 3 | **Reject for now** — per-release packaging; `zipfile`/`hashlib`/subprocess already native-speed; no evidence of bottleneck |
| 5 | `check_simd.py` → Rust (`std::arch::is_x86_feature_detected`) | 4 | 1 | 5 | 5 | **Reject** — one-shot dev-machine probe, not shipped; pointless translation (§8 of project prompt) |
| 6 | New in-browser Rust library (e.g. PAK parser via GN `rust_library` + C++ FFI) | 1 | 1 | 1 | 1 | **Defer/reject as Phase 1** — duplicates Chromium's existing C++ PAK handling (not inspectable in this repo), forces Chromium-tree FFI, `-Ctarget-feature`/toolchain coupling; only justified by a profiled in-browser bottleneck, which does not exist yet |

Also evaluated and rejected: `infra/cgpt` (prebuilt x86-64 ELF ChromeOS GPT utility — no source
in repo, nothing to migrate), `other/rework-windows` Rust patches (they *patch Chromium's stdlib
sources*; rewriting them in Thorium Rust is meaningless), `build.py`/`clean.py`/`get_repo.py`/
`reset_depot_tools.py` (thin wrappers), `infra/APPIMAGE/pkg2appimage` (upstream shell script),
all `logos/**/build_app_icon.py` (one-off asset generation), `infra/macos/*.mjs` smoke tests.
**Explicitly out of scope per prompt §8:** Blink, V8, networking, GPU, sandbox, core IPC — none
of these exist as editable source in this repo anyway (patch-only), which further confirms
candidates 1–2 are the only honest Rust surface today.

---

## 5. Top pick in detail — `pak_src` (existing Rust PAK utility)

**Rationale:** It is the repo's only Rust, already shipped to users, fully isolated (CLI binary,
no FFI), with visible whole-archive buffering in the pack path and a discard-decompress in the
brotli path. It is the only candidate where (i) a baseline binary + fixtures already exist,
(ii) byte-identical-output verification is already automated, and (iii) rollback is "revert one
crate commit; checked-in prebuilts + `SHA256SUMS` keep shipping via `setup.py`/`package_tools.py`
unchanged". No invented speedup is claimed — the experiment must earn its keep (§5.4).

### 5.1 Proposed GN integration route (two tracks)
- **Track 1 — shipping (recommended now, no GN):** keep standalone Cargo exactly as today
  (`pak_src/build.py`, `--locked`, pinned CI Rust 1.85.0, musl/msvc targets, atomic publish).
  Rationale: disconnects the utility from Chromium's pinned toolchain drift, preserves the
  glibc-independent musl builds, zero risk to browser build.
- **Track 2 — experiment (post-sync only, default OFF, NOT TESTED):** add overlay files through
  the *existing* `setup.py` overlay mechanism (`src/third_party/pak/BUILD.gn` copied to
  `//third_party/pak/`, where `setup.py:227-230` already installs PAK metadata) declaring a
  Chromium `rust_executable` from the same `pak_src/src/*.rs` + vendored crates
  (`brotli-decompressor`, `ini_core`, `memmap2` availability in `//third_party/rust` at M160
  must be audited on a synced tree first — **NOT TESTED here**), gated by a new arg
  (e.g. `thorium_build_pak_with_gn = false`). When enabled, its output replaces the
  `setup.py` copy step into `out/thorium/pak`. Known divergences to resolve before enabling:
  Chromium pinned Rust (M160 rev above) vs standalone 1.85.0; MSRV 1.59 crate pins
  (`memmap2 =0.5.10`, `libc =0.2.147`) vs Chromium-vendored versions; `+crt-static` windows
  rustflag has no automatic GN equivalent; musl static linking vs Chromium host toolchain.

### 5.2 FFI / copy-minimization design
- **Shipping design: no FFI.** Process boundary; data crosses only as files. This is already
  optimal for a developer utility and is why candidate 1 outranks any FFI design.
- **Internal copy fixes to experiment with (each independently benchmarkable):**
  1. *Streaming pack:* compute offsets from per-file `metadata().len()` (+8-byte brotli header
     adjustment where applicable), write header/entries/aliases, then `io::copy` each resource
     file straight to the `BufWriter` — eliminating `Vec<PakFileContent>` whole-archive residency
     and the `pak_pack_index_vec` double buffer on the CLI path. Keep the Vec API for tests.
  2. *Brotli size:* keep count-decompress only if streaming (1) shows it dominates; alternative
     (store decompressed size in `pak_index.ini`) changes an interchange format — compat risk,
     needs format-version care, do not do silently.
  3. *Unpack:* prefer mmap path by default where available (already implemented behind `-m`);
     keep per-file writes (zero-copy slices from the map today).
  4. Path `String` clones in `pak_pack`/`pak_unpack` are minor; switch hot internals to `&Path`
     only if profiling complains. No new `unsafe`; the two `from_utf8_unchecked` sites and
     unaligned-header accesses stay as-is unless replaced with checked equivalents measured equal.
- *If* a C++ consumer ever appears (Track 2 library reuse): borrow `(ptr, len)` slices in,
  stream output through a writer/callback out, never return owned `Vec<u8>`/`String` across
  the boundary, `#[repr(C)]` pod structs only, panic=`abort` profile already set — document
  unwinding incompatibility explicitly.

### 5.3 Test plan
- Existing: 36 inline unit tests (`cargo test` via `pak_src/build.py test`) covering args,
  INI parse (incl. Edge-v5), format detection, pack path/vec equivalence, mmap-vs-buffered
  unpack equivalence (`pak_unpack.rs: pak_unpack_path_with_mmap_matches_buffered_output`),
  invalid-brotli error mapping (`pak_file_io.rs`).
- Integration (already in `pak_src/build.py test --fixture …` + CI): byte-for-byte round-trip
  on real v4/v5/Brotli/Edge fixtures per platform binary; `sha256sum --check SHA256SUMS`;
  `setup.py` copy smoke (binary lands in `out/thorium/`); `package_tools.py` checksum/ELF-arch
  verification path. Add: regression fixture asserting streaming-pack output is byte-identical
  to current output for every fixture; error-path tests (truncated header, offset overflow —
  `checked_add_usize`/`PakPackResourceOffsetOverflow` already exist).

### 5.4 Benchmark plan vs original (all NOT TESTED until run)
- Fixtures: real `resources.pak` / `chrome_100_percent.pak` from a Thorium build (not in repo;
  `build.py test --fixture` accepts explicit paths, never downloads).
- Harness: same machine/runner, alternating old/new binaries, ≥5 runs each: wall time,
  peak RSS (`/usr/bin/time -v` or runner telemetry), output size + SHA-256 equality gate.
  Criterion microbenches for `pak_read_files`, `brotli_calculate_decompressed_size`,
  `pak_pack_index_vec` if a library harness is wanted.
- Keep criterion: byte-identical output **and** (peak RSS materially lower on pack *or*
  wall-time lower beyond run-to-run noise) with no per-command regression on unpack.
  Otherwise revert — per prompt §8/§13, unjustified Rust churn does not merge.

### 5.5 Rollback strategy
Single-crate change: revert the `pak_src` commit(s); checked-in prebuilts + `SHA256SUMS` in
`pak_src/binaries/` are untouched by source-only changes, so `setup.py` and
`infra/tools/package_tools.py` keep working with zero interface change (same filenames/flags).
Track 2, if ever enabled, rolls back by flipping its GN arg to `false` (copy-step path).
No Chromium patch in `other/*.patch` depends on `pak_src` internals.

---

## 6. Open questions / NOT TESTED register
- All performance magnitudes (pack RSS/time, brotli-count cost share, mmap default win): **NOT TESTED** — no build was performed (gh-API-only mandate).
- Track 2 GN route (crate availability in M160 `//third_party/rust`, `rust_executable` template details): **NOT TESTED** — requires a synced Chromium tree, out of scope here.
- Exhaustive `rust_library` sweep of all 531 patch/diff files: **NOT TESTED** (name/category scan + tree evidence used instead; `gh search code` returned false-zero results).
- Whether `sync_grd_strings.py` is slow enough to justify candidate 2: **NOT TESTED** (no profile exists in repo).
