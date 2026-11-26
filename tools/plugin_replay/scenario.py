"""Validate saved gesture sequences and screen regions before starting a host."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ACTIONS = {"up", "down", "click", "double_click", "long_press", "long_press_release", "context_menu"}
Box = tuple[int, int, int, int]


def fields(value: Any, allowed: set[str], where: str) -> dict:
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError(f"Invalid fields in {where}: expected {sorted(allowed)}")
    return value


def number(value: Any, low: int, high: int, name: str) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def label(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


@dataclass(frozen=True)
class Fault:
    mode: str
    stage: str
    delay_ms: int
    method: str


@dataclass(frozen=True)
class Step:
    name: str
    gesture: str
    observe_ms: int
    anchors: tuple[str, ...]
    change: str | None
    shift_y: int | None
    expect_text: str | None
    fault: Fault | None


@dataclass(frozen=True)
class Scenario:
    name: str
    ready_text: str | None
    regions: dict[str, Box]
    steps: tuple[Step, ...]
    interval_ms: int

    @classmethod
    def load(cls, path: Path) -> "Scenario":
        spec = fields(
            json.loads(path.read_text()),
            {"name", "ready_text", "regions", "steps", "interval_ms", "gesture_gap_ms"},
            "scenario",
        )
        regions: dict[str, Box] = {}
        table = spec.get("regions", {})
        if not isinstance(table, dict):
            raise TypeError("regions must be a map of named rectangles")
        for name, rect in table.items():
            if not isinstance(rect, list) or len(rect) != 4 or any(type(v) is not int for v in rect):
                raise ValueError(f"Invalid rectangle {name}")
            x, y, width, height = rect
            if min(x, y) < 0 or min(width, height) <= 0 or x + width > 576 or y + height > 288:
                raise ValueError(f"Region {name} is outside the 576x288 display")
            regions[label(name, "region name")] = (x, y, x + width, y + height)
        if not isinstance(spec.get("steps"), list) or not spec["steps"]:
            raise ValueError("Provide at least one replay step")
        gap = number(spec.get("gesture_gap_ms", 160), 20, 5000, "gesture_gap_ms")
        steps = []
        for raw in spec["steps"]:
            item = fields(
                raw,
                {"name", "gestures", "observe_ms", "anchors", "change", "shift_y", "expect_text", "fault"},
                "step",
            )
            name = label(item.get("name"), "step name")
            gestures, anchors = item.get("gestures"), item.get("anchors", [])
            if (
                not isinstance(gestures, list)
                or not gestures
                or not all(isinstance(g, str) and g in ACTIONS for g in gestures)
            ):
                raise ValueError(f"{name}: supply supported gestures")
            change = item.get("change")
            if (
                not isinstance(anchors, list)
                or not all(isinstance(a, str) and a in regions for a in anchors)
                or (change is not None and (not isinstance(change, str) or change not in regions))
            ):
                raise ValueError(f"{name}: unknown screen region")
            shift = item.get("shift_y")
            if shift is not None:
                if change is None:
                    raise ValueError(f"{name}: shift_y requires a change region")
                height = regions[change][3] - regions[change][1]
                if number(shift, 1 - height, height - 1, "shift_y") == 0:
                    raise ValueError("shift_y must be nonzero")
            expectation = label(item["expect_text"], "expect_text") if "expect_text" in item else None
            fault = None
            if "fault" in item:
                f = fields(item["fault"], {"mode", "stage", "method", "delay_ms"}, "fault")
                mode, stage = f.get("mode"), f.get("stage", "write")
                if mode not in ("drop", "delay") or stage not in ("write", "reply"):
                    raise ValueError(f"{name}: unsupported display fault")
                delay = number(f.get("delay_ms"), 1, 60000, "delay_ms") if mode == "delay" else 0
                if mode == "drop" and "delay_ms" in f:
                    raise ValueError("drop has no delay_ms")
                fault = Fault(mode, stage, delay, label(f.get("method", "textContainerUpgrade"), "method"))
            for index, gesture in enumerate(gestures[:-1], 1):
                prefix = f"{name} ({index}/{len(gestures)}: {gesture})"
                steps.append(Step(prefix, gesture, gap, (), None, None, None, None))
            steps.append(
                Step(
                    name,
                    gestures[-1],
                    number(item.get("observe_ms", 650), 100, 90000, "observe_ms"),
                    tuple(anchors),
                    change,
                    shift,
                    expectation,
                    fault,
                )
            )
        if len({step.name for step in steps}) != len(steps):
            raise ValueError("Replay step names must be unique")
        return cls(
            label(spec.get("name"), "scenario name"),
            label(spec["ready_text"], "ready_text") if "ready_text" in spec else None,
            regions,
            tuple(steps),
            number(spec.get("interval_ms", 20), 8, 500, "interval_ms"),
        )
