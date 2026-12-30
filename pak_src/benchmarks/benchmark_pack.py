#!/usr/bin/env python3
"""Byte-identical correctness checks and benchmarks for the pak pack CLI.

Contract (invoked exactly once by the rust-pak-optimization workflow):

    python3 pak_src/benchmarks/benchmark_pack.py \
        --original <bin> --optimized <bin> --out-dir <dir> --runs <int>

CLI surface used (verified against pak_src/src/main.rs, pak_args.rs and
pak_help.txt on branch rust/pak-streaming-optimization):

    pack:   <bin> -p <pak_index.ini> <output.pak>
    unpack: <bin> -u <input.pak> <output_directory>

Pack input is a pak_index.ini (see pak_index.rs): a [Global] section with
version/encoding, a [Resources] section mapping resource ids to file names
relative to the ini's directory (optionally suffixed with
:::BrotliCompressed or :::Raw), and an optional [Alias] section. This
harness generates such ini files plus the referenced resources as
deterministic fixtures, packs each fixture with both binaries, compares
the outputs byte-for-byte (SHA-256), unpacks both outputs and compares the
unpacked trees, then benchmarks pack with alternating binary order.

Measurements: wall time via time.perf_counter(), CPU time via
resource.getrusage(resource.RUSAGE_CHILDREN) user+sys deltas, peak RSS
only via "/usr/bin/time -v" when available (rusage ru_maxrss is a
cumulative maximum across all children and is deliberately NOT used as a
per-run value). Allocations are not measurable at the CLI level and are
reported as null / NOT TESTED, never invented.

Exit codes: 0 = all comparisons equal and benchmarks completed;
1 = byte mismatch, error-parity violation, or operational failure
(including a missing/unexecutable binary); 2 = usage error (argparse).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import resource
except ImportError:  # pragma: no cover - non-Unix fallback
    resource = None  # type: ignore[assignment]

BASE_SEED = 20261230
TIME_BIN = Path("/usr/bin/time")
MAXRSS_RE = re.compile(r"Maximum resident set size \(kbytes\)\s*:\s*(\d+)")
TAIL_CHARS = 1000

# Brotli stream (quality 5, lgwin 22) decompressing to b"hello brotli world"
# (18 bytes), reused from Agent 1's pak_pack_streaming_matches_vec_for_brotli_resource
# test in pak_pack.rs. Marked in the ini with the :::BrotliCompressed suffix.
BROTLI_PAYLOAD = bytes(
    [
        139, 8, 128, 104, 101, 108, 108, 111, 32, 98, 114, 111, 116, 108, 105,
        32, 119, 111, 114, 108, 100, 3,
    ]
)

NOT_TESTED_ALLOCATIONS = (
    "NOT TESTED: number of allocations is not measurable at the CLI level"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tail(text: str) -> str:
    return text[-TAIL_CHARS:] if text else ""


def seeded_bytes(rng: random.Random, count: int) -> bytes:
    """Deterministic bytes from a seeded RNG (stable across Python versions)."""
    if count <= 0:
        return b""
    out = bytearray()
    while len(out) < count:
        chunk = min(65536, count - len(out))
        out.extend(rng.getrandbits(chunk * 8).to_bytes(chunk, "little"))
    return bytes(out)


def write_bytes(root: Path, rel_name: str, data: bytes) -> Path:
    path = root / rel_name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def write_seeded_file(root: Path, rel_name: str, rng: random.Random, size: int) -> Path:
    path = root / rel_name
    path.parent.mkdir(parents=True, exist_ok=True)
    remaining = size
    with open(path, "wb") as handle:
        while remaining > 0:
            chunk = seeded_bytes(rng, min(65536, remaining))
            handle.write(chunk)
            remaining -= len(chunk)
    return path


def write_ini(root: Path, version: int, resources, suffixes=None) -> Path:
    suffixes = suffixes or {}
    lines = [
        "[Global]",
        "version=%d" % version,
        "encoding=0",
        "",
        "[Resources]",
    ]
    for resource_id, file_name in resources:
        lines.append("%d=%s%s" % (resource_id, file_name, suffixes.get(file_name, "")))
    ini_path = root / "pak_index.ini"
    ini_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return ini_path


# --------------------------------------------------------------------------
# Fixtures. Each builder writes resources under root and returns
# (version, [(resource_id, file_name), ...], {file_name: ini_suffix}).
# --------------------------------------------------------------------------


def build_small(root: Path, rng: random.Random):
    write_bytes(root, "1.txt", b"hello pak\n" * 4)
    write_bytes(root, "2.bin", seeded_bytes(rng, 512))
    write_bytes(root, "3.txt", b"")  # empty file edge case
    return 4, [(1, "1.txt"), (2, "2.bin"), (3, "3.txt")], {}


def build_medium(root: Path, rng: random.Random):
    resources = []
    for index in range(1, 51):  # ~50 files, KB-scale each
        name = "res-%03d.dat" % index
        write_seeded_file(root, name, rng, rng.randint(1024, 8192))
        resources.append((index, name))
    return 5, resources, {}


def build_large(root: Path, rng: random.Random):
    resources = []
    for index, mib in ((1, 6), (2, 5), (3, 5)):  # 16 MiB total, few files
        name = "large-%d.bin" % index
        write_seeded_file(root, name, rng, mib * 1024 * 1024)
        resources.append((index, name))
    return 4, resources, {}


def build_many_small(root: Path, rng: random.Random):
    resources = []
    for index in range(1, 321):  # >= 300 tiny files
        name = "small-%03d.txt" % index
        write_seeded_file(root, name, rng, rng.randint(0, 64))
        resources.append((index, name))
    return 5, resources, {}


def build_brotli(root: Path, rng: random.Random):
    del rng  # fixed payload reused from Agent 1's unit test
    write_bytes(root, "1.br", BROTLI_PAYLOAD)
    write_bytes(root, "2.txt", b"after")
    suffixes = {"1.br": ":::BrotliCompressed"}
    return 4, [(1, "1.br"), (2, "2.txt")], suffixes


def build_unusual_spaces(root: Path, rng: random.Random):
    write_bytes(root, "file with spaces.txt", b"spaces ok\n")
    write_bytes(root, "a b c.bin", seeded_bytes(rng, 64))
    return 4, [(1, "file with spaces.txt"), (2, "a b c.bin")], {}


def build_unusual_unicode(root: Path, rng: random.Random):
    write_bytes(root, "ünïcödé-€.txt", "unicode ok\n".encode("utf-8"))
    write_bytes(root, "资源-ファイル.txt", seeded_bytes(rng, 64))
    return 4, [(1, "ünïcödé-€.txt"), (2, "资源-ファイル.txt")], {}


def build_unusual_nested(root: Path, rng: random.Random):
    write_bytes(root, "sub/inner.txt", b"nested ok\n")
    write_bytes(root, "sub/deep/deeper.bin", seeded_bytes(rng, 128))
    write_bytes(root, "top.txt", b"top\n")
    return 4, [(1, "sub/inner.txt"), (2, "sub/deep/deeper.bin"), (3, "top.txt")], {}


# name, builder, both-binaries-failing-identically is acceptable error parity.
# Error parity is only allowed for the brotli and unusual-name classes: if the
# format rejects such a fixture, both binaries must fail identically (recorded,
# not counted as a mismatch). Core fixtures must pack successfully.
FIXTURES = [
    ("small", build_small, False),
    ("medium", build_medium, False),
    ("large", build_large, False),
    ("many-small", build_many_small, False),
    ("brotli", build_brotli, True),
    ("unusual-spaces", build_unusual_spaces, True),
    ("unusual-unicode", build_unusual_unicode, True),
    ("unusual-nested", build_unusual_nested, True),
]


def fixture_seeds() -> dict:
    return {name: BASE_SEED + index for index, (name, _b, _p) in enumerate(FIXTURES)}


# --------------------------------------------------------------------------
# Subprocess measurement helpers
# --------------------------------------------------------------------------


def children_cpu_seconds():
    if resource is None:
        return None
    try:
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    except (ValueError, OSError):
        return None
    return usage.ru_utime + usage.ru_stime


def time_v_available():
    return TIME_BIN.is_file() and os.access(str(TIME_BIN), os.X_OK)


def run_measured(cmd):
    """Run cmd once; return wall time, CPU-time delta, and (if cmd is the
    /usr/bin/time -v wrapper) the child's peak RSS parsed from stderr."""
    cpu_before = children_cpu_seconds()
    started = time.perf_counter()
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        returncode = proc.returncode
        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
    except OSError as exc:
        returncode = None
        stdout = ""
        stderr = "failed to execute %r: %s" % (cmd[0], exc)
    wall = time.perf_counter() - started
    cpu_after = children_cpu_seconds()
    cpu_delta = None
    if cpu_before is not None and cpu_after is not None:
        cpu_delta = cpu_after - cpu_before
    rss_bytes = None
    match = MAXRSS_RE.search(stderr)
    if match:
        rss_bytes = int(match.group(1)) * 1024  # GNU time reports KiB
    return {
        "returncode": returncode,
        "wall_seconds": wall,
        "cpu_seconds": cpu_delta,
        "rss_bytes": rss_bytes,
        "stdout_tail": tail(stdout),
        "stderr_tail": tail(stderr),
    }


def pack_result(binary: str, ini_path: Path, out_path: Path, use_time: bool) -> dict:
    cmd = ([str(TIME_BIN), "-v"] if use_time else []) + [
        binary,
        "-p",
        str(ini_path),
        str(out_path),
    ]
    result = run_measured(cmd)
    result["output_exists"] = out_path.is_file()
    result["output_size_bytes"] = None
    result["output_sha256"] = None
    if result["returncode"] == 0 and result["output_exists"]:
        result["output_size_bytes"] = out_path.stat().st_size
        result["output_sha256"] = sha256_file(out_path)
    return result


def unpack_result(binary: str, pak_path: Path, out_dir: Path) -> dict:
    result = run_measured([binary, "-u", str(pak_path), str(out_dir)])
    return {
        "returncode": result["returncode"],
        "stdout_tail": result["stdout_tail"],
        "stderr_tail": result["stderr_tail"],
        "output_dir_exists": out_dir.is_dir(),
    }


def snapshot_tree(root: Path) -> dict:
    """Map of relative POSIX path -> {sha256, size_bytes} for every file."""
    tree = {}
    if not root.is_dir():
        return tree
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            tree[rel] = {
                "sha256": sha256_file(path),
                "size_bytes": path.stat().st_size,
            }
    return tree


def summarize(values):
    """Median/min/max over the non-None values; all None if there are none."""
    present = [value for value in values if value is not None]
    if not present:
        return {"median": None, "min": None, "max": None, "count": 0}
    return {
        "median": statistics.median(present),
        "min": min(present),
        "max": max(present),
        "count": len(present),
    }


def empty_binary_stats(reason):
    return {
        "completed_runs": 0,
        "failed_runs": 0,
        "wall_seconds": {"median": None, "min": None, "max": None, "count": 0},
        "cpu_seconds": {"median": None, "min": None, "max": None, "count": 0},
        "cpu_status": "NOT TESTED: %s" % reason,
        "rss_bytes": {"median": None, "min": None, "max": None, "count": 0},
        "rss_status": "NOT TESTED: %s" % reason,
        "throughput_bytes_per_sec": None,
        "output_size_bytes": None,
        "output_sha256": None,
        "allocations": None,
        "allocations_status": NOT_TESTED_ALLOCATIONS,
        "runs_detail": [],
    }


def binary_stats(runs_detail, input_bytes, correctness_sha256, use_time):
    completed = [
        run
        for run in runs_detail
        if run["returncode"] == 0 and run["output_sha256"] == correctness_sha256
    ]
    wall = summarize([run["wall_seconds"] for run in completed])
    cpu = summarize([run["cpu_seconds"] for run in completed])
    rss = summarize([run["rss_bytes"] for run in completed])
    if rss["count"]:
        rss_status = (
            "measured: maximum resident set size from /usr/bin/time -v "
            "(reported KiB converted to bytes)"
        )
    elif use_time:
        rss_status = "NOT TESTED: /usr/bin/time -v output unparsable for every run"
    else:
        rss_status = "NOT TESTED: /usr/bin/time -v unavailable"
    cpu_status = (
        "measured: RUSAGE_CHILDREN user+sys delta around the child process"
        if cpu["count"]
        else "NOT TESTED: resource.getrusage unavailable"
    )
    throughput = None
    if wall["median"]:
        throughput = input_bytes / wall["median"]
    output_size = None
    sizes = [run["output_size_bytes"] for run in completed if run["output_size_bytes"] is not None]
    if sizes:
        output_size = int(round(statistics.median(sizes)))
    return {
        "completed_runs": len(completed),
        "failed_runs": len(runs_detail) - len(completed),
        "wall_seconds": wall,
        "cpu_seconds": cpu,
        "cpu_status": cpu_status,
        "rss_bytes": rss,
        "rss_status": rss_status,
        "throughput_bytes_per_sec": throughput,
        "output_size_bytes": output_size,
        "output_sha256": correctness_sha256,
        "allocations": None,
        "allocations_status": NOT_TESTED_ALLOCATIONS,
        "runs_detail": runs_detail,
    }


# --------------------------------------------------------------------------
# Per-fixture correctness + benchmarks
# --------------------------------------------------------------------------


def run_fixture(name, builder, allow_error_parity, seed, binaries, runs, work_dir, errors):
    fixture_dir = work_dir / name
    input_dir = fixture_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    version, resources, suffixes = builder(input_dir, rng)
    ini_path = write_ini(input_dir, version, resources, suffixes)
    input_bytes = sum(
        path.stat().st_size
        for path in input_dir.rglob("*")
        if path.is_file() and path.name != "pak_index.ini"
    )

    original_bin, optimized_bin = binaries["original"], binaries["optimized"]
    orig_pak = fixture_dir / "original.pak"
    opt_pak = fixture_dir / "optimized.pak"
    orig_pack = pack_result(original_bin, ini_path, orig_pak, use_time=False)
    opt_pack = pack_result(optimized_bin, ini_path, opt_pak, use_time=False)

    corr = {
        "status": "fail",
        "hash_equal": None,
        "original": {
            "returncode": orig_pack["returncode"],
            "output_sha256": orig_pack["output_sha256"],
            "output_size_bytes": orig_pack["output_size_bytes"],
            "stderr_tail": orig_pack["stderr_tail"],
        },
        "optimized": {
            "returncode": opt_pack["returncode"],
            "output_sha256": opt_pack["output_sha256"],
            "output_size_bytes": opt_pack["output_size_bytes"],
            "stderr_tail": opt_pack["stderr_tail"],
        },
        "error_parity": False,
        "unpack": {
            "status": "skipped",
            "equal": None,
            "original": None,
            "optimized": None,
            "tree_original": None,
            "tree_optimized": None,
        },
        "details": [],
    }

    both_ok = orig_pack["returncode"] == 0 and opt_pack["returncode"] == 0
    both_failed = orig_pack["returncode"] not in (0, None) and opt_pack["returncode"] not in (0, None) \
        and orig_pack["returncode"] != 0 and opt_pack["returncode"] != 0
    # A None returncode means the process could not be executed at all; that is
    # an operational failure for either binary, never error parity.
    exec_failed = orig_pack["returncode"] is None or opt_pack["returncode"] is None

    if both_ok and not exec_failed:
        if orig_pack["output_sha256"] is None or opt_pack["output_sha256"] is None:
            corr["details"].append("a pack reported success but produced no output file")
            errors.append("fixture '%s': pack reported success but produced no output file" % name)
        else:
            corr["hash_equal"] = orig_pack["output_sha256"] == opt_pack["output_sha256"]
            if corr["hash_equal"]:
                corr["status"] = "pass"
            else:
                corr["details"].append(
                    "packed outputs differ: original sha256=%s size=%s; "
                    "optimized sha256=%s size=%s"
                    % (
                        orig_pack["output_sha256"],
                        orig_pack["output_size_bytes"],
                        opt_pack["output_sha256"],
                        opt_pack["output_size_bytes"],
                    )
                )
                errors.append(
                    "fixture '%s': byte mismatch (original sha256=%s, optimized sha256=%s)"
                    % (name, orig_pack["output_sha256"], opt_pack["output_sha256"])
                )
    elif both_failed and not exec_failed and allow_error_parity:
        corr["status"] = "error-parity"
        corr["error_parity"] = True
        corr["details"].append(
            "both binaries rejected this fixture identically "
            "(original returncode=%s, optimized returncode=%s); recorded as "
            "error parity, not counted as a mismatch"
            % (orig_pack["returncode"], opt_pack["returncode"])
        )
        corr["unpack"]["status"] = "skipped-pack-error-parity"
    elif both_failed and not exec_failed:
        corr["details"].append("both binaries failed to pack a valid fixture")
        errors.append(
            "fixture '%s': both binaries failed (original returncode=%s, "
            "optimized returncode=%s)" % (name, orig_pack["returncode"], opt_pack["returncode"])
        )
        corr["unpack"]["status"] = "skipped-pack-failed"
    elif exec_failed:
        corr["details"].append("a binary could not be executed")
        errors.append("fixture '%s': a binary could not be executed" % name)
        corr["unpack"]["status"] = "skipped-pack-failed"
    else:
        corr["details"].append(
            "one binary succeeded and the other failed (original returncode=%s, "
            "optimized returncode=%s)" % (orig_pack["returncode"], opt_pack["returncode"])
        )
        errors.append(
            "fixture '%s': error-parity violation (original returncode=%s, "
            "optimized returncode=%s)"
            % (name, orig_pack["returncode"], opt_pack["returncode"])
        )
        corr["unpack"]["status"] = "skipped-pack-failed"

    # Unpack both packs (each with its own binary) and compare trees.
    if corr["status"] == "pass":
        orig_dir = fixture_dir / "unpacked-original"
        opt_dir = fixture_dir / "unpacked-optimized"
        orig_unpack = unpack_result(original_bin, orig_pak, orig_dir)
        opt_unpack = unpack_result(optimized_bin, opt_pak, opt_dir)
        corr["unpack"]["original"] = orig_unpack
        corr["unpack"]["optimized"] = opt_unpack
        if orig_unpack["returncode"] == 0 and opt_unpack["returncode"] == 0:
            tree_original = snapshot_tree(orig_dir)
            tree_optimized = snapshot_tree(opt_dir)
            equal = tree_original == tree_optimized
            corr["unpack"]["equal"] = equal
            corr["unpack"]["tree_original"] = tree_original
            corr["unpack"]["tree_optimized"] = tree_optimized
            if equal:
                corr["unpack"]["status"] = "pass"
            else:
                corr["unpack"]["status"] = "fail"
                corr["status"] = "fail"
                corr["details"].append("unpacked resource trees differ")
                errors.append("fixture '%s': unpacked resource trees differ" % name)
        else:
            corr["unpack"]["status"] = "fail"
            corr["status"] = "fail"
            corr["unpack"]["equal"] = None
            corr["details"].append(
                "unpack failed (original returncode=%s, optimized returncode=%s)"
                % (orig_unpack["returncode"], opt_unpack["returncode"])
            )
            errors.append(
                "fixture '%s': unpack failed (original returncode=%s, "
                "optimized returncode=%s)"
                % (name, orig_unpack["returncode"], opt_unpack["returncode"])
            )

    # Benchmarks: alternating order per iteration to reduce bias.
    benchmarks = {
        "status": "skipped",
        "skip_reason": None,
        "execution_order": [],
        "runs": runs,
        "original": empty_binary_stats("benchmarks skipped"),
        "optimized": empty_binary_stats("benchmarks skipped"),
    }
    if both_ok and not exec_failed and orig_pack["output_sha256"] and opt_pack["output_sha256"]:
        use_time = time_v_available()
        details = {"original": [], "optimized": []}
        expected_sha = {
            "original": orig_pack["output_sha256"],
            "optimized": opt_pack["output_sha256"],
        }
        for iteration in range(runs):
            order = ["original", "optimized"] if iteration % 2 == 0 else ["optimized", "original"]
            for label in order:
                benchmarks["execution_order"].append(label)
                out_path = fixture_dir / ("bench-%s-%d.pak" % (label, iteration))
                run = pack_result(binaries[label], ini_path, out_path, use_time=use_time)
                record = {
                    "iteration": iteration,
                    "label": label,
                    "returncode": run["returncode"],
                    "wall_seconds": run["wall_seconds"],
                    "cpu_seconds": run["cpu_seconds"],
                    "rss_bytes": run["rss_bytes"],
                    "output_size_bytes": run["output_size_bytes"],
                    "output_sha256": run["output_sha256"],
                    "output_hash_matches_correctness": (
                        run["output_sha256"] == expected_sha[label]
                    ),
                }
                if run["returncode"] == 0 and run["output_sha256"] != expected_sha[label]:
                    corr["details"].append(
                        "benchmark run %d (%s) output hash differs from the "
                        "correctness run" % (iteration, label)
                    )
                    errors.append(
                        "fixture '%s': benchmark run %d (%s) output hash changed"
                        % (name, iteration, label)
                    )
                    corr["status"] = "fail"
                details[label].append(record)
                if out_path.is_file():
                    out_path.unlink()
        benchmarks["status"] = "completed"
        benchmarks["original"] = binary_stats(
            details["original"], input_bytes, orig_pack["output_sha256"], use_time
        )
        benchmarks["optimized"] = binary_stats(
            details["optimized"], input_bytes, opt_pack["output_sha256"], use_time
        )
        for label in ("original", "optimized"):
            stats = benchmarks[label]
            if stats["failed_runs"]:
                corr["status"] = "fail"
                errors.append(
                    "fixture '%s': %s benchmark had %d failed run(s)"
                    % (name, label, stats["failed_runs"])
                )
    else:
        benchmarks["skip_reason"] = (
            "NOT TESTED: pack did not succeed for both binaries "
            "(correctness status=%s)" % corr["status"]
        )
        benchmarks["original"] = empty_binary_stats(benchmarks["skip_reason"])
        benchmarks["optimized"] = empty_binary_stats(benchmarks["skip_reason"])

    result = {
        "name": name,
        "seed": seed,
        "version": version,
        "file_count": len(resources),
        "input_bytes": input_bytes,
        "allow_error_parity": allow_error_parity,
        "status": corr["status"],
        "correctness": corr,
        "benchmarks": benchmarks,
    }
    if corr["status"] == "pass":
        print("[%s] correctness=pass hash_equal=true unpack_equal=true benchmarks=%s"
              % (name, benchmarks["status"]))
    elif corr["status"] == "error-parity":
        print("[%s] correctness=error-parity (both binaries rejected identically) "
              "benchmarks=skipped" % name)
    else:
        print("[%s] correctness FAIL: %s" % (name, "; ".join(corr["details"]) or "mismatch"),
              file=sys.stderr)
    return result


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------


def build_environment(original_arg, optimized_arg, binary_info, time_available):
    return {
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python_version": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "time_v_available": bool(time_available),
        "time_v_path": str(TIME_BIN) if time_available else None,
        "rss_method": (
            "peak RSS from /usr/bin/time -v Maximum resident set size (KiB)"
            if time_available
            else "NOT TESTED: /usr/bin/time -v unavailable"
        ),
        "cpu_method": (
            "resource.getrusage(RUSAGE_CHILDREN) user+sys delta per child"
            if resource is not None
            else "NOT TESTED: resource module unavailable"
        ),
        "binaries": {
            "original": binary_info(original_arg),
            "optimized": binary_info(optimized_arg),
        },
    }


def fmt_seconds(value):
    return "NOT TESTED" if value is None else "%.6g" % value


def fmt_bytes_int(value):
    return "NOT TESTED" if value is None else "%d" % int(round(value))


def fmt_throughput(value):
    return "NOT TESTED" if value is None else "%.6g" % value


def render_markdown(report: dict) -> str:
    env = report["environment"]
    lines = []
    lines.append("# PAK pack benchmark and byte-identical correctness report")
    lines.append("")
    lines.append("## Environment")
    lines.append("")
    lines.append("- Platform: %s" % env["platform"])
    lines.append("- Python version: %s" % env["python_version"])
    lines.append("- CPU count: %s" % env["cpu_count"])
    lines.append("- Machine: %s" % env["machine"])
    for label in ("original", "optimized"):
        info = env["binaries"][label]
        lines.append(
            "- %s binary: `%s` (sha256=%s, size_bytes=%s)"
            % (label.capitalize(), info["path"], info["sha256"], info["size_bytes"])
        )
    lines.append("- Benchmark runs per binary per fixture: %s" % report["config"]["runs"])
    lines.append(
        "- Execution order: alternating original/optimized per iteration "
        "(original first on even iterations, optimized first on odd iterations)"
    )
    lines.append("- Base seed: %s (per-fixture seeds in benchmark.json)" % report["config"]["seed"])
    lines.append("- Overall status: **%s**" % report["overall_status"])
    lines.append("")
    lines.append("Methods: wall time via time.perf_counter(); CPU time via "
                 "resource.getrusage(RUSAGE_CHILDREN) user+sys delta measured around "
                 "the child process (the /usr/bin/time wrapper when used); throughput = input bytes / "
                 "median wall time. Peak RSS is reported only from /usr/bin/time -v; "
                 "rusage ru_maxrss is a cumulative maximum across all children and is "
                 "intentionally not used as a per-run peak. Allocations are NOT TESTED "
                 "(not measurable at the CLI level). Median is the headline statistic; "
                 "min/max show variation.")
    lines.append("")
    lines.append("## Correctness (byte-identical)")
    lines.append("")
    if not report["fixtures"]:
        lines.append("- NOT TESTED: no fixtures were run (see errors below).")
    for fixture in report["fixtures"]:
        corr = fixture["correctness"]
        lines.append(
            "- **%s**: status=%s, hash_equal=%s, unpack_equal=%s, input_bytes=%d, "
            "file_count=%d, version=%s"
            % (
                fixture["name"],
                fixture["status"],
                corr["hash_equal"],
                corr["unpack"]["equal"],
                fixture["input_bytes"],
                fixture["file_count"],
                fixture["version"],
            )
        )
        lines.append(
            "  - original sha256=%s size_bytes=%s returncode=%s"
            % (
                corr["original"]["output_sha256"],
                corr["original"]["output_size_bytes"],
                corr["original"]["returncode"],
            )
        )
        lines.append(
            "  - optimized sha256=%s size_bytes=%s returncode=%s"
            % (
                corr["optimized"]["output_sha256"],
                corr["optimized"]["output_size_bytes"],
                corr["optimized"]["returncode"],
            )
        )
        for detail in corr["details"]:
            lines.append("  - %s" % detail)
    lines.append("")
    lines.append("## Benchmarks (pack only)")
    lines.append("")
    lines.append(
        "| Fixture | Binary | Median wall (s) | Wall min-max (s) | Median CPU (s) | "
        "Median RSS (bytes) | Throughput (bytes/s) | Output size (bytes) |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for fixture in report["fixtures"]:
        bench = fixture["benchmarks"]
        if bench["status"] != "completed":
            lines.append(
                "| %s | original | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | "
                "NOT TESTED | NOT TESTED |" % fixture["name"]
            )
            lines.append(
                "| %s | optimized | NOT TESTED | NOT TESTED | NOT TESTED | NOT TESTED | "
                "NOT TESTED | NOT TESTED |" % fixture["name"]
            )
            continue
        for label in ("original", "optimized"):
            stats = bench[label]
            wall, cpu, rss = stats["wall_seconds"], stats["cpu_seconds"], stats["rss_bytes"]
            if wall["count"]:
                wall_range = "%s-%s" % (fmt_seconds(wall["min"]), fmt_seconds(wall["max"]))
            else:
                wall_range = "NOT TESTED"
            rss_text = fmt_bytes_int(rss["median"]) if rss["count"] else "NOT TESTED"
            lines.append(
                "| %s | %s | %s | %s | %s | %s | %s | %s |"
                % (
                    fixture["name"],
                    label,
                    fmt_seconds(wall["median"]),
                    wall_range,
                    fmt_seconds(cpu["median"]) if cpu["count"] else "NOT TESTED",
                    rss_text,
                    fmt_throughput(stats["throughput_bytes_per_sec"]),
                    fmt_bytes_int(stats["output_size_bytes"])
                    if stats["output_size_bytes"] is not None
                    else "NOT TESTED",
                )
            )
    lines.append("")
    lines.append("## NOT TESTED / unmeasured fields")
    lines.append("")
    lines.append("- Allocations: NOT TESTED for every fixture and binary "
                 "(not measurable at the CLI level; reported as null in JSON).")
    for fixture in report["fixtures"]:
        bench = fixture["benchmarks"]
        if bench["status"] != "completed":
            lines.append(
                "- Benchmarks for '%s': %s" % (fixture["name"], bench.get("skip_reason"))
            )
            continue
        for label in ("original", "optimized"):
            stats = bench[label]
            if not stats["rss_bytes"]["count"]:
                lines.append(
                    "- Peak RSS for '%s' (%s): %s" % (fixture["name"], label, stats["rss_status"])
                )
            if not stats["cpu_seconds"]["count"]:
                lines.append(
                    "- CPU time for '%s' (%s): %s" % (fixture["name"], label, stats["cpu_status"])
                )
    lines.append("")
    lines.append("## Errors")
    lines.append("")
    if report["errors"]:
        for error in report["errors"]:
            lines.append("- %s" % error)
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


def write_reports(out_dir: Path, report: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "benchmark.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")
    (out_dir / "BENCHMARKS.md").write_text(render_markdown(report), encoding="utf-8")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Byte-identical correctness checks and benchmarks for pak pack."
    )
    parser.add_argument("--original", required=True, help="path to the original pak binary")
    parser.add_argument("--optimized", required=True, help="path to the optimized pak binary")
    parser.add_argument("--out-dir", required=True, help="directory for benchmark.json/BENCHMARKS.md")
    parser.add_argument(
        "--runs",
        type=int,
        default=5,
        help="benchmark iterations per binary per fixture (positive integer, default 5)",
    )
    args = parser.parse_args(argv)
    if args.runs <= 0:
        parser.error("--runs must be a positive integer (got %r)" % (args.runs,))
    return args


def binary_info(arg_value):
    path = Path(arg_value)
    info = {"path": arg_value, "sha256": None, "size_bytes": None, "executable": False}
    if path.is_file():
        info["size_bytes"] = path.stat().st_size
        info["executable"] = os.access(str(path), os.X_OK)
        if info["executable"]:
            info["sha256"] = sha256_file(path)
    return info


def main(argv=None) -> int:
    args = parse_args(argv)
    out_dir = Path(args.out_dir)
    environment = build_environment(
        args.original, args.optimized, binary_info, time_v_available()
    )
    seeds = fixture_seeds()
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": environment,
        "config": {
            "runs": args.runs,
            "seed": BASE_SEED,
            "seeds": seeds,
            "order": (
                "alternating per iteration (original first on even iterations, "
                "optimized first on odd iterations)"
            ),
        },
        "seeds": seeds,
        "fixtures": [],
        "overall_status": "fail",
        "all_hashes_equal": False,
        "errors": [],
        "notes": [
            "Allocations are NOT TESTED: not measurable at the CLI level (null).",
            "Peak RSS is measured only via /usr/bin/time -v when available; "
            "RUSAGE_CHILDREN ru_maxrss is a cumulative maximum and is not used "
            "as a per-run peak.",
            "Error parity is recorded (not counted as a mismatch) only for the "
            "brotli and unusual-name fixtures when both binaries reject the "
            "fixture identically.",
        ],
    }

    # Missing/unexecutable binary: fail clearly (non-zero) before any fixture.
    problems = []
    for label, arg_value in (("original", args.original), ("optimized", args.optimized)):
        info = environment["binaries"][label]
        if not Path(arg_value).is_file():
            problems.append("%s binary not found: %s" % (label, arg_value))
        elif not info["executable"]:
            problems.append("%s binary is not executable: %s" % (label, arg_value))
    if problems:
        for problem in problems:
            print("error: %s" % problem, file=sys.stderr)
        report["errors"] = problems
        try:
            write_reports(out_dir, report)
        except OSError as exc:
            print("error: could not write reports to %s: %s" % (out_dir, exc), file=sys.stderr)
        return 1

    binaries = {"original": args.original, "optimized": args.optimized}
    errors = []
    try:
        with tempfile.TemporaryDirectory(prefix="pak-benchmark-") as tmp:
            work_dir = Path(tmp)
            for name, builder, allow_parity in FIXTURES:
                result = run_fixture(
                    name,
                    builder,
                    allow_parity,
                    seeds[name],
                    binaries,
                    args.runs,
                    work_dir,
                    errors,
                )
                report["fixtures"].append(result)
    except OSError as exc:
        errors.append("operational failure: %s" % exc)
        print("error: operational failure: %s" % exc, file=sys.stderr)

    report["errors"] = errors
    report["all_hashes_equal"] = all(
        fixture["correctness"]["hash_equal"] is True
        for fixture in report["fixtures"]
        if fixture["correctness"]["hash_equal"] is not None
    ) and not errors and len(report["fixtures"]) == len(FIXTURES)
    report["overall_status"] = (
        "pass"
        if not errors
        and len(report["fixtures"]) == len(FIXTURES)
        and all(fixture["status"] in ("pass", "error-parity") for fixture in report["fixtures"])
        else "fail"
    )

    try:
        write_reports(out_dir, report)
    except OSError as exc:
        print("error: could not write reports to %s: %s" % (out_dir, exc), file=sys.stderr)
        return 1

    if report["overall_status"] == "pass":
        print(
            "RESULT pass: all comparisons equal (%d fixtures); wrote %s and %s"
            % (
                len(report["fixtures"]),
                out_dir / "benchmark.json",
                out_dir / "BENCHMARKS.md",
            )
        )
        return 0
    print("RESULT fail: %s" % "; ".join(errors), file=sys.stderr)
    print(
        "wrote %s and %s" % (out_dir / "benchmark.json", out_dir / "BENCHMARKS.md"),
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
