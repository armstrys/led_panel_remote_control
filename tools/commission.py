"""Commission a panel wall: agree on the vocabulary, show a letter card, turn
the answers into exact settings.toml lines.

    uv run --project server python tools/commission.py \\
        --cols 2 --rows 1 --panel-width 64 --panel-height 32 \\
        --order "reading order" --answers "A CCW, B CW"

Rounds 1-2 (wall size + letter order) and 3 (orientation) come in as arguments
or answers; the tool renders and self-checks the candidate profile server-side
before it asks anyone to look at glass, then prints the `PANEL_*` lines for
`settings.toml` (and the `panel_rotations` string for the manifest query).

Answer alphabet (one word per panel letter, from `skills/led-panel-publish/references/commissioning.md`):
    OK · CW · CCW · 180 · MIRRORED
`CW`/`CCW`/`180` are the clockwise correction the server applies to that
panel's slice so the picture reads upright. `MIRRORED` is a ribbon/bracket
fault, not a mounting correction, and is reported rather than written.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import render  # noqa: E402
import testcard  # noqa: E402

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
ANSWERS = {"OK": 0, "CW": 90, "CCW": 270, "180": 180, "MIRRORED": "MIRRORED"}


def letters(count: int) -> list[str]:
    return [ALPHABET[i] if i < len(ALPHABET) else str(i + 1) for i in range(count)]


def parse_order(text: str | None, count: int) -> list[str]:
    """Round 2: which letters are visible, in viewer reading order."""
    want = letters(count)
    text = (text or "reading order").strip()
    low = text.lower()
    if low in ("", "reading order", "ok"):
        return want
    if low == "reversed":
        return list(reversed(want))
    match = re.fullmatch(r"swap\s+([a-z0-9]+)\s*/\s*([a-z0-9]+)", low)
    if match:
        a, b = match.group(1).upper(), match.group(2).upper()
        if a not in want or b not in want:
            raise ValueError(f"swap names a letter that is not on the wall: {text}")
        return [b if x == a else a if x == b else x for x in want]
    tokens = [t.upper() for t in re.split(r"[\s,]+", text) if t]
    if len(tokens) == count and set(tokens) == set(want):
        return tokens
    raise ValueError(f"cannot read order answer {text!r}; try 'reading order', 'reversed' or 'swap A/B'")


def parse_orient(text: str, count: int) -> dict[str, int | str]:
    """Round 3: `A OK, B 180` -> corrections keyed by panel letter."""
    valid = set(letters(count))
    out: dict[str, int | str] = {}
    pattern = re.compile(r"([A-Za-z][A-Za-z0-9]*)\s+(OK|CW|CCW|180|MIRRORED)", re.I)
    for match in pattern.finditer(text or ""):
        letter, word = match.group(1).upper(), match.group(2).upper()
        if letter not in valid:
            raise ValueError(f"unknown panel letter {letter}")
        out[letter] = ANSWERS[word]
    if not out:
        raise ValueError("no answers found; use e.g. 'A OK, B 180'")
    missing = [x for x in letters(count) if x not in out]
    if missing:
        raise ValueError("missing an answer for " + ", ".join(missing))
    return out


def profile_for(
    panel_width: int,
    panel_height: int,
    cols: int,
    rows: int,
    corrections: dict[str, int | str] | None = None,
) -> render.Profile:
    """Candidate profile from rounds 1 and 3 (native panel grid)."""
    width, height = panel_width * cols, panel_height * rows
    corr = corrections or {}
    rots = tuple(int(corr.get(letter, 0)) for letter in letters(cols * rows))
    return render.Profile(
        width=width, height=height, rotation=0, mirror=False,
        panel_width=panel_width, panel_height=panel_height,
        panel_rotations=rots,
    )


def viewer_card(profile: render.Profile):
    """The letter card authored in the viewer's frame for this profile."""
    layout = render.panel_layout(profile)
    return testcard.card(
        layout["viewer_w"], layout["viewer_h"],
        layout["across_v"], layout["down_v"],
    )


def rotated(tile: np.ndarray, degrees: int) -> np.ndarray:
    if degrees == 90:
        return np.rot90(tile, -1)
    if degrees == 180:
        return np.rot90(tile, 2)
    if degrees == 270:
        return np.rot90(tile, 1)
    return tile


def ambiguous_corrections(profile: render.Profile, image) -> dict[str, list[int]]:
    """Panel letters whose candidate rotations cannot be told apart by pixels."""
    arr = np.asarray(image.convert("RGB"), dtype=np.uint8)
    layout = render.panel_layout(profile)
    mw, mh = layout["mounted_w"], layout["mounted_h"]
    out: dict[str, list[int]] = {}
    for index, letter in enumerate(letters(len(profile.panel_rotations))):
        vr, vc = divmod(index, layout["across_v"])
        tile = arr[vr * mh : (vr + 1) * mh, vc * mw : (vc + 1) * mw]
        groups: list[list[int]] = []
        for rotation in (0, 90, 180, 270):
            candidate = rotated(tile, rotation)
            for group in groups:
                if candidate.shape == rotated(tile, group[0]).shape and np.array_equal(
                    candidate, rotated(tile, group[0])
                ):
                    group.append(rotation)
                    break
            else:
                groups.append([rotation])
        duplicates = [g for g in groups if len(g) > 1]
        if duplicates:
            out[letter] = duplicates[0]
    return out


def self_check(profile: render.Profile, image) -> tuple[bool, str]:
    """Render the candidate profile and compare to the viewer image.

    The round trip `render_frame` -> native bytes -> `unorient_panels` must
    reproduce the authored card exactly for the profile to be declared right.
    """
    arr = np.asarray(image.convert("RGB"), dtype=np.uint8)
    try:
        frame = render.render_frame(arr, profile)
        layout = render.panel_layout(profile)
    except ValueError as exc:
        return False, str(exc)
    indices = np.frombuffer(frame, dtype=np.uint8).reshape(
        profile.height, profile.width
    )
    viewer = render.unorient_panels(indices, profile)
    if viewer.shape[:2] != (layout["viewer_h"], layout["viewer_w"]):
        return False, "viewer frame size does not match the mounted panel layout"
    expected = render.quantize_rgb332(arr)
    if not np.array_equal(viewer, expected):
        return False, "server simulation does not match the viewer card"
    return True, "simulation round-trips upright"


def settings_lines(
    panel_width: int,
    panel_height: int,
    cols: int,
    rows: int,
    answers: dict[str, int | str],
    order: list[str] | None = None,
) -> list[str]:
    ordered = letters(cols * rows)
    for letter in ordered:
        if answers.get(letter) == "MIRRORED":
            raise ValueError(
                f"panel {letter} is MIRRORED: a flipped bracket is a ribbon/bracket "
                "fault, not a rotation the server can apply"
            )
    rotations = ",".join(str(int(answers[letter])) for letter in ordered)
    lines = [
        f"PANEL_WIDTH = {panel_width}",
        f"PANEL_HEIGHT = {panel_height}",
        f"PANELS_ACROSS = {cols}",
        f"PANELS_DOWN = {rows}",
        f'PANEL_ROTATIONS = "{rotations}"',
    ]
    expected = letters(cols * rows)
    if order is not None and order != expected:
        lines.append(
            f"# warning: letters are seen as {' '.join(order)} (not reading order); "
            "the server's chain order must follow reading order"
        )
    return lines


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Commission panel mountings and print settings.toml lines.")
    ap.add_argument("--panel-width", type=int, default=64)
    ap.add_argument("--panel-height", type=int, default=32)
    ap.add_argument("--cols", "--panels-across", dest="cols", type=int, default=1)
    ap.add_argument("--rows", "--panels-down", dest="rows", type=int, default=1)
    ap.add_argument("--order", default="reading order",
                    help="round 2 answer: 'reading order', 'reversed' or 'swap A/B'")
    ap.add_argument("--answers", help="round 3 answers, e.g. 'A OK, B 180'")
    ap.add_argument("--image", help="write the viewer letter card PNG here")
    ap.add_argument("--publish", action="store_true", help="publish the card to a device")
    ap.add_argument("--server", default=None)
    ap.add_argument("--token", default=None)
    ap.add_argument("--device", default="probe")
    ap.add_argument("--playlist", default="commission")
    ap.add_argument("--hold-ms", type=int, default=10000)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        order = parse_order(args.order, args.cols * args.rows)
    except ValueError as exc:
        raise SystemExit(str(exc))

    # The card is authored before orientations are known: zero corrections is
    # the declared geometry's viewer frame.
    declared = profile_for(args.panel_width, args.panel_height, args.cols, args.rows)
    card = viewer_card(declared)
    if args.image:
        card.save(args.image)
        print(f"wrote {args.image} ({card.width}x{card.height} viewer frame)")

    ok, why = self_check(declared, card)
    if not ok:
        raise SystemExit(f"self-check failed for declared geometry: {why}")
    duplicates = ambiguous_corrections(declared, card)
    for letter, group in duplicates.items():
        print(f"self-check: panel {letter} looks the same at {group}; ask its orientation another way")

    answers = args.answers
    if answers is None:
        if not sys.stdin.isatty():
            raise SystemExit("--answers is required when not interactive")
        answers = input("Panel answers (e.g. A OK, B 180): ")
    try:
        parsed = parse_orient(answers, args.cols * args.rows)
        lines = settings_lines(
            args.panel_width, args.panel_height, args.cols, args.rows, parsed, order
        )
    except ValueError as exc:
        raise SystemExit(str(exc))

    candidate = profile_for(
        args.panel_width, args.panel_height, args.cols, args.rows, parsed
    )
    candidate_card = viewer_card(candidate)
    ok, why = self_check(candidate, candidate_card)
    if not ok:
        raise SystemExit(f"self-check failed for the answered profile: {why}")
    if candidate_card.size != card.size:
        print(
            f"note: quarter-turn mountings change the viewer wall to "
            f"{candidate_card.width}x{candidate_card.height}; re-publish the "
            f"letter card at that size for round 4"
        )
    print(why)

    if args.publish:
        import io

        from publisher import Publisher

        server = args.server or ""
        token = args.token or ""
        if not server or not token:
            raise SystemExit("--publish needs --server and --token (or SERVER_URL/PUBLISH_TOKEN)")
        buf = io.BytesIO()
        card.save(buf, format="PNG")
        result = Publisher(server, token).show(
            buf.getvalue(), args.playlist, args.device, args.hold_ms, "commission"
        )
        print(f"published letter card to {args.playlist} -> {args.device} ({result.content_id})")

    print()
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
