"""Blit gate for the RAM-only path (SPEC.md §7).

Copy this file to CIRCUITPY as `code.py`, open the serial console, and report
what it prints. Measures a full-frame write loop on this board's real display.

Set TILE to 2 for a 2x2 chained 64x32 wall (measures 4x the pixels).
"""

import gc
import os
import sys
import time

import board
import displayio
import framebufferio
import rgbmatrix

PANEL_WIDTH = 64
PANEL_HEIGHT = 32
TILE = 1
SERPENTINE = True
BIT_DEPTH = 3

CLIP_BYTES = 131072
FRAMES = 20
GATE_FPS = 12

W = PANEL_WIDTH * TILE
H = PANEL_HEIGHT * TILE


def report():
    try:
        with open("boot_out.txt") as f:
            print("boot_out.txt:", f.read().strip().replace("\n", " | "))
    except OSError as exc:
        print("boot_out.txt unreadable:", exc)
    print("circuitpython:", sys.implementation.version)
    print("board:", getattr(os.uname(), "machine", "?"))


def make_palette():
    try:
        from palette import PALETTE

        return PALETTE
    except ImportError:
        return tuple((i, i, i) for i in range(256))


def main():
    report()
    gc.collect()
    print("mem_free before:", gc.mem_free())

    try:
        buf = bytearray(CLIP_BYTES)
    except MemoryError:
        print(f"FAIL: cannot allocate bytearray({CLIP_BYTES}) - PSRAM not available")
        return
    # Distinct per-pixel values so the write loop cannot be optimised away.
    for i in range(len(buf)):
        buf[i] = i & 0xFF
    print(f"bytearray({CLIP_BYTES}): ok, mem_free after:", gc.mem_free())

    matrix = rgbmatrix.RGBMatrix(
        width=W,
        height=H,
        bit_depth=BIT_DEPTH,
        rgb_pins=[
            board.MTX_R1,
            board.MTX_G1,
            board.MTX_B1,
            board.MTX_R2,
            board.MTX_G2,
            board.MTX_B2,
        ],
        addr_pins=[
            board.MTX_ADDRA,
            board.MTX_ADDRB,
            board.MTX_ADDRC,
            board.MTX_ADDRD,
        ],
        clock_pin=board.MTX_CLK,
        latch_pin=board.MTX_LAT,
        output_enable_pin=board.MTX_OE,
        tile=TILE,
        serpentine=SERPENTINE,
        doublebuffer=False,
    )
    display = framebufferio.FramebufferDisplay(matrix)
    palette = displayio.Palette(256)
    for i, color in enumerate(make_palette()):
        palette[i] = color
    bitmap = displayio.Bitmap(W, H, 256)
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    gc.collect()
    print("mem_free with clip buffer + bitmap:", gc.mem_free())

    def write_frame(bitmap=bitmap, buf=buf, w=W, h=H):
        i = 0
        for y in range(h):
            for x in range(w):
                bitmap[x, y] = buf[i]
                i += 1

    pixels = W * H

    t0 = time.monotonic()
    for _ in range(FRAMES):
        write_frame()
    ms_write = (time.monotonic() - t0) * 1000 / FRAMES

    t0 = time.monotonic()
    for _ in range(FRAMES):
        write_frame()
        display.refresh()
    ms_write_refresh = (time.monotonic() - t0) * 1000 / FRAMES

    fps_write = 1000 / ms_write
    fps_refresh = 1000 / ms_write_refresh
    per_pixel_us = ms_write * 1000 / pixels
    print(f"display: {W}x{H} ({pixels} px)")
    print(f"write loop:        {ms_write:.1f} ms/frame  ({fps_write:.1f} fps)")
    print(f"write + refresh(): {ms_write_refresh:.1f} ms/frame  ({fps_refresh:.1f} fps)")
    print(f"per pixel: {per_pixel_us:.2f} us")
    print(f"2048-pixel frame: {per_pixel_us * 2048 / 1000:.1f} ms")
    print(f"GATE >= {GATE_FPS} fps at 64x32:", "PASS" if fps_refresh >= GATE_FPS else "FAIL")

    # Leave something visible so you know the panel is alive.
    for y in range(H):
        for x in range(W):
            bitmap[x, y] = ((x * 8) // W * 32 + (y * 8) // H * 4) & 0xFF
    display.refresh()
    print("done")


main()
