# Packaged plugin replay

Run one gesture script against a candidate Even Hub package, optionally with a baseline. The runner uses the official Even Hub simulator's input and glasses screenshot endpoints. The HTML report opens from disk and lets you scrub both displays at the same gesture time. Each build also has a JSON timeline.

## Run the Helper regression

Use Python 3.14 with Pillow and the Even Hub simulator (tested with 0.9.5 on macOS). The runner finds the simulator in the candidate project's `node_modules/.bin` or on `PATH`. Use `--simulator /path/to/evenhub-simulator` for archived builds. A logged-in desktop session is needed for the native simulator window.

From this checkout:

```sh
./blackwall plugin-test scenarios/plugins/helper-swipe.json /path/to/candidate/helper.ehpk \
  --baseline /path/to/previous/helper.ehpk \
  --fixture-js scenarios/plugins/helper-formula-fixture.js
```

This replays Home selection, predictive entry of “collision,” formula reading in both directions, a delayed update, a dropped update, and another swipe after recovery. The local fixture supplies a deterministic answer and a placeholder key for the simulator. Smaller, independent recovery cases are in `scenarios/plugins/helper-drop.json` and `scenarios/plugins/helper-recovery.json`. They run without a fixture.

The command prints the path to `index.html`. Use `--output /path/to/new-directory` for a permanent report. Exit 0 means the candidate passed, 1 means a candidate assertion failed, and 2 means the run could not be completed. Baseline failures are recorded independently. An assertion-free gesture is a navigation step.

## Write a scenario

```json
{
  "name": "Reader swipe",
  "ready_text": "Chapter summary",
  "regions": {
    "title": [0, 0, 100, 28],
    "body": [0, 35, 552, 190],
    "footer": [0, 226, 576, 34]
  },
  "steps": [
    {
      "name": "Advance three lines",
      "gestures": ["down"],
      "anchors": ["title", "footer"],
      "change": "body",
      "shift_y": -81,
      "expect_text": "4/10"
    }
  ]
}
```

- Region coordinates are `[left, top, width, height]` on the 576 by 288 display. Pick the fixed part of a header if it also contains a changing page counter.
- Every gesture is captured, including intermediate inputs in a sequence. Assertions and faults apply to the last gesture of the named step. Supported inputs are `up`, `down`, `click`, `double_click`, `long_press`, `long_press_release`, and `context_menu`.
- `anchors` compares each sampled frame to the display immediately before the gesture. `change` requires that the settled region differ. Optional signed `shift_y` also requires exact overlap of visible content across the vertical offset. Helper uses 27-pixel lines, so three lines moving up is -81.
- `expect_text` matches a substring in the final completed display write during that gesture. This checks the bridge payload. Use a pixel assertion to verify visible output. `ready_text` optionally waits for matching startup output and a stable, nonblank display before replay.
- Default timings are 20 ms between capture attempts, 160 ms observation for intermediate gestures, and 650 ms for the final gesture. Override with scenario-level `interval_ms` and `gesture_gap_ms` and step-level `observe_ms`. Sampling uses actual elapsed times. An anchor check also fails if the early swipe animation was inadequately sampled.
- Supply a trusted local `--fixture-js` when a sequence needs predictable setup or a network response. It runs alongside the packaged page and is identified by hash in the report. Use test data. Run folders contain glasses screenshots and may contain private display text.

## Delay or drop an update

Add a fault to a step. It is consumed by one matching display request after the last gesture is armed. The default method is `textContainerUpgrade`. Startup, page rebuild, and image updates can also be targeted by SDK method name.

```json
{
  "name": "Recover while idle",
  "gestures": ["down"],
  "fault": {"mode": "delay", "stage": "write", "delay_ms": 5250},
  "observe_ms": 7400,
  "change": "body",
  "expect_text": "4/10"
}
```

Use `"mode": "drop"` without `delay_ms` to leave the request pending. At stage `write`, the fault happens before native dispatch. At stage `reply`, the simulator already handled the write and only the response to the plugin is delayed or lost. The observation window stays idle after the gesture. Include a subsequent gesture to check that the app continues to respond.

## Read the result

Each gesture has before and sampled frames, fixed-region checks, and a shared time slider. Expand its timeline to see the gesture, display request, native dispatch, host reply, delivered reply and observed pixel changes. Request IDs tie the bridge events together. A menu animation can change pixels before the app writes new content.

The comparison identifies the first sampled difference and the first difference in settled pixels or assertion outcomes. Two hosts can draw the same transition at slightly different times. The report shows each capture's actual time. Package and fixture hashes, scenario hash, simulator version and both builds' results are in `report.json`; the full per-host event record includes startup. Identical visible frames share a single PNG.

Local EHPK v1 packages from the CLI are decoded in memory and their SHA-512 content digest is verified. Each build runs sequentially in a fresh simulator process with its own local origin and configuration. The bridge observer runs in the served entry page. Timing includes that instrumentation. These captures exercise simulated display output; physical R1 transport and optical display behavior require device testing.

## Verified example

On macOS with Even Hub simulator 0.9.5, the combined Helper scenario captured 25 gestures per package. Helper 0.1.12 passed all 42 assertions. Helper 0.1.11 passed 23; its first menu swipe moved both fixed regions. The new reader moved 81 pixels in each direction and recovered from a 5.25-second delayed write and a dropped write while idle. A fresh-launch drop test reproduced the old freeze independently. Separate controls checked delayed and missing replies after native dispatch and confirmed that an intentionally wrong fixed-region assertion returned exit 1.
