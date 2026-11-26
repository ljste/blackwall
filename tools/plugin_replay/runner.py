"""Drive an isolated Even Hub simulator and replay one saved gesture sequence."""
import json
import os
import signal
import socket
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from .frames import FrameStore, difference, scrolled, visible
from .host import Trace, serve
from .package import Plugin
from .scenario import Scenario, Step


class Simulator:
    def __init__(self, port: int) -> None:
        self.api = f"http://127.0.0.1:{port}/api/"

    def call(self, endpoint: str, data: dict | None = None) -> bytes:
        payload = None if data is None else json.dumps(data).encode()
        request = Request(self.api + endpoint, data=payload, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=3) as response:
            return response.read()

    def gesture(self, action: str, trace: Trace) -> None:
        trace.record({"kind": "gesture", "action": action})
        self.call("input", {"action": action})


@contextmanager
def launch(executable: str, url: str, log: Path) -> Iterator[tuple[Simulator, subprocess.Popen]]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with TemporaryDirectory(prefix="blackwall-plugin-host-") as temporary, log.open("wb") as output:
        config = Path(temporary) / "config.toml"
        config.write_text("")
        process = subprocess.Popen(
            [executable, url, "--automation-port", str(port), "--config", str(config), "--no-glow"],
            cwd=temporary,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            yield Simulator(port), process
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=4)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def wait_ready(sim: Simulator, process: subprocess.Popen, trace: Trace, expected: str | None) -> None:
    deadline = monotonic() + 22
    previous = ""
    stable_since = monotonic()
    while monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Simulator exited during startup ({process.returncode}); see simulator.log")
        replies = [e for e in trace.snapshot() if e["kind"] == "reply-delivered"]
        if replies and (not expected or expected in replies[-1]["matches"]):
            try:
                png = sim.call("screenshot/glasses")
                if visible(png).getbbox():
                    if png == previous and monotonic() - stable_since >= 0.25:
                        return
                    if png != previous:
                        previous, stable_since = png, monotonic()
            except (OSError, URLError):
                pass
        sleep(0.05)
    raise RuntimeError(
        "Startup did not reach the expected display and stable visible pixels; see timeline and simulator.log"
    )


def replay_step(
    step: Step, spec: Scenario, sim: Simulator, trace: Trace, store: FrameStore
) -> dict[str, Any]:
    step_index = len(trace.snapshot())
    trace.record({"kind": "step", "name": step.name})
    before = visible(sim.call("screenshot/glasses"))
    before_file = store.save(before)
    samples, changes = [], {}
    anchor_max = {name: 0 for name in step.anchors}
    start_index = len(trace.snapshot())
    trace.arm(step.fault)
    start = monotonic()
    sim.gesture(step.gesture, trace)
    next_tick = start
    last_file = before_file
    while True:
        image = visible(sim.call("screenshot/glasses"))
        elapsed = round((monotonic() - start) * 1000, 2)
        observed_at = trace.now()
        name = store.save(image)
        if name != last_file:
            trace.record({"kind": "pixels-changed", "observed_ms": observed_at, "frame": name})
            last_file = name
        samples.append({"ms": elapsed, "frame": name})
        for region in step.anchors:
            delta = difference(before, image, spec.regions[region])
            if delta > anchor_max[region]:
                anchor_max[region] = delta
                changes[region] = {"ms": elapsed, "frame": name, "pixels": delta}
        if elapsed >= step.observe_ms:
            break
        next_tick = max(next_tick + spec.interval_ms / 1000, monotonic())
        sleep(max(0, min(next_tick, start + step.observe_ms / 1000) - monotonic()))
    trace.arm(None)
    events = trace.snapshot()[start_index:]
    checks = {f"{region} stayed fixed": peak == 0 for region, peak in anchor_max.items()}
    if step.anchors:
        early = [0, *(s["ms"] for s in samples if s["ms"] <= 400), min(400, step.observe_ms)]
        checks["sampled swipe animation"] = (
            samples[0]["ms"] <= 65 and max(b - a for a, b in pairwise(early)) <= 100
        )
    if step.change:
        checks[f"{step.change} advanced"] = difference(before, image, spec.regions[step.change]) > 0
    if step.change and step.shift_y is not None:
        checks[f"{step.change} scrolled {step.shift_y:+d} pixels"] = scrolled(
            before, image, spec.regions[step.change], step.shift_y
        )
    if step.expect_text:
        replies = [e for e in events if e["kind"] == "reply-delivered"]
        checks["expected display text delivered"] = bool(
            replies and step.expect_text in replies[-1]["matches"]
        )
    if step.fault:
        hits = [
            e
            for e in events
            if e["kind"] == "fault" and e["mode"] == step.fault.mode and e["stage"] == step.fault.stage
        ]
        checks["fault injected exactly once"] = len(hits) == 1
    return {
        "name": step.name,
        "action": step.gesture,
        "before": before_file,
        "samples": samples,
        "checks": checks,
        "timeline": trace.snapshot()[step_index:],
        "anchor_changes": changes,
        "expect_text": step.expect_text,
        "passed": all(checks.values()),
    }


def replay(
    plugin: Plugin, spec: Scenario, simulator: str, output: Path, fixture: Path | None, store: FrameStore
) -> dict:
    output.mkdir()
    trace = Trace()
    result: dict[str, Any] = {
        "package": plugin.package_id,
        "version": plugin.version,
        "sha256": plugin.digest,
        "steps": [],
        "passed": False,
    }
    try:
        with (
            serve(plugin, spec, trace, fixture) as url,
            launch(simulator, url, output / "simulator.log") as (sim, process),
        ):
            wait_ready(sim, process, trace, spec.ready_text)
            for step in spec.steps:
                observation = replay_step(step, spec, sim, trace, store)
                result["steps"].append(observation)
                outcome = "PASS" if observation["checks"] else "INPUT"
                print(f"  {outcome if observation['passed'] else 'FAIL'}  {step.name}", flush=True)
            result["passed"] = all(item["passed"] for item in result["steps"])
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    finally:
        (output / "timeline.json").write_text(json.dumps(trace.snapshot(), indent=2))
    return result
