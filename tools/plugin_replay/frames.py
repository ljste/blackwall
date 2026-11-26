"""Sample visible simulator pixels and compare the requested parts of the display."""
from bisect import bisect_left
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops

from .scenario import Box


def visible(png: bytes) -> Image.Image:
    with Image.open(BytesIO(png)) as src:
        if src.size != (576, 288):
            raise ValueError(f"Unexpected glasses screen size: {src.size}")
        rgba = src.convert("RGBA")
    background = Image.new("RGB", rgba.size, "black")
    background.paste(rgba, mask=rgba.getchannel("A"))
    return background


def difference(left: Image.Image, right: Image.Image, region: Box | None = None) -> int:
    if region:
        left, right = left.crop(region), right.crop(region)
    diff = ImageChops.difference(left, right)
    red, green, blue = diff.split()
    hist = ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()
    return diff.width * diff.height - hist[0]


def scrolled(before: Image.Image, after: Image.Image, region: Box, shift_y: int) -> bool:
    x0, y0, x1, y1 = region
    top, bottom = y0 + max(0, -shift_y), y1 - max(0, shift_y)
    original = before.crop((x0, top, x1, bottom))
    shifted = after.crop((x0, top + shift_y, x1, bottom + shift_y))
    return original.getbbox() is not None and not ImageChops.difference(original, shifted).getbbox()


@dataclass
class FrameStore:
    directory: Path

    def save(self, frame: Image.Image) -> str:
        name = sha256(frame.tobytes()).hexdigest() + ".png"
        target = self.directory / name
        if not target.exists():
            frame.save(target, compress_level=1)
        return name


def nearest_sample(samples: list[dict], times: list[float], target: float) -> dict:
    index = bisect_left(times, target)
    neighbors = samples[max(0, index - 1) : min(len(samples), index + 1)]
    return min(neighbors, key=lambda sample: abs(sample["ms"] - target))


def compare_steps(baseline: dict, candidate: dict) -> list[dict[str, Any]]:
    differences = []
    for left, right in zip(baseline["steps"], candidate["steps"], strict=True):
        # Match frames by time after the same input, never by capture index.
        samples = right["samples"]
        transient = None
        left_times = [s["ms"] for s in left["samples"]]
        right_times = [s["ms"] for s in samples]
        for timestamp in sorted(set(left_times + right_times)):
            a = nearest_sample(left["samples"], left_times, timestamp)
            b = nearest_sample(samples, right_times, timestamp)
            if a["frame"] != b["frame"]:
                transient = {"baseline": a, "candidate": b}
                break
        check_delta = left["checks"] != right["checks"]
        settled = left["samples"][-1]["frame"] != samples[-1]["frame"]
        initial = left["before"] != right["before"]
        if initial or transient or settled or check_delta:
            differences.append(
                {
                    "step": left["name"],
                    "initial": initial,
                    "first_sample_difference": transient,
                    "settled": settled,
                    "assertions_differ": check_delta,
                }
            )
    return differences
