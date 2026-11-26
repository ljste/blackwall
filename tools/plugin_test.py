"""Run a packaged plugin test on the Even Hub simulator."""
import argparse
import shutil
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from plugin_replay.frames import FrameStore, compare_steps
from plugin_replay.package import Plugin
from plugin_replay.report import write_report
from plugin_replay.runner import replay
from plugin_replay.scenario import Scenario


def main() -> int:
    parser = argparse.ArgumentParser(prog="blackwall plugin-test", description=__doc__)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--fixture-js", type=Path, help="Optional trusted local setup loaded before the app")
    parser.add_argument("--simulator", help="Even Hub simulator executable or npm launcher")
    parser.add_argument("--output", type=Path, help="New report directory")
    args = parser.parse_args()
    try:
        local = args.candidate.resolve().parent / "node_modules" / ".bin" / "evenhub-simulator"
        simulator = (
            shutil.which(args.simulator)
            if args.simulator
            else shutil.which(str(local)) or shutil.which("evenhub-simulator")
        )
        if not simulator:
            raise ValueError("Even Hub simulator not found; provide --simulator PATH")
        version = subprocess.run(
            [simulator, "--version"], capture_output=True, text=True, timeout=8, check=True
        ).stdout.strip()
        spec = Scenario.load(args.scenario)
        packages = {}
        if args.baseline:
            packages["baseline"] = Plugin.load(args.baseline)
        packages["candidate"] = Plugin.load(args.candidate)
        if len({p.package_id for p in packages.values()}) != 1:
            raise ValueError("Baseline and candidate must have the same package ID")
        fixture_hash = sha256(args.fixture_js.read_bytes()).hexdigest() if args.fixture_js else None
        output = (
            args.output or (Path(tempfile.gettempdir()) / ("blackwall-plugin-" + uuid4().hex[:10]))
        ).resolve()
        output.mkdir(parents=True, exist_ok=False, mode=0o700)
        print("Report:", output / "index.html", flush=True)
        frames = FrameStore(output / "frames")
        frames.directory.mkdir()
        runs = {}
        for role, package in packages.items():
            print(role, package.package_id, package.version, flush=True)
            runs[role] = replay(package, spec, simulator, output / role, args.fixture_js, frames)
            if runs[role].get("error"):
                print(runs[role]["error"], file=sys.stderr)
        errors = any("error" in run for run in runs.values())
        differences = (
            compare_steps(runs["baseline"], runs["candidate"]) if args.baseline and not errors else None
        )
        report = {
            "engine": "Even Hub simulator",
            "simulator_version": version,
            "scenario": spec.name,
            "scenario_sha256": sha256(args.scenario.read_bytes()).hexdigest(),
            "fixture_sha256": fixture_hash,
            "steps": [s.name for s in spec.steps],
            "runs": runs,
            "differences": differences,
        }
        write_report(output, report)
        if differences:
            print("First observed difference:", differences[0]["step"])
        return 2 if errors else int(not runs["candidate"]["passed"])
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        print("Blackwall plugin-test:", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
