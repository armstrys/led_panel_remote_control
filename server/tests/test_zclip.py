from app import zclip


def test_pack_unpack_round_trip():
    frames = [bytes([i]) * 16 for i in range(3)]
    data = zclip.pack(frames, [100, 250, 1000], 4, 4)
    assert len(data) == 8 + 4 * 3 + 3 * 16
    parsed = zclip.unpack(data)
    assert parsed["frame_count"] == 3
    assert parsed["durations"] == [100, 250, 1000]
    assert parsed["frames"] == frames
    assert (parsed["width"], parsed["height"]) == (4, 4)


def test_frames_fitting_budget():
    assert zclip.frames_fitting(131072, 64, 32) == 63
    assert zclip.frames_fitting(131072, 64, 64) == 31
    assert zclip.frames_fitting(20528, 64, 32) == 10
    assert zclip.frames_fitting(12, 64, 32) == 0
    assert zclip.frames_fitting(0, 64, 32) == 0


def test_scale_durations_stretches_clamps_and_folds_remainder():
    assert zclip.scale_durations([1000], 3000) == [3000]
    assert zclip.scale_durations([1000, 1000], 1000) == [500, 500]
    assert zclip.scale_durations([1000] * 3, 1000) == [333, 333, 334]
    assert sum(zclip.scale_durations([10, 1000], 100)) == 100
    assert zclip.scale_durations([10, 1000], 100)[0] == zclip.MIN_FRAME_MS
    assert zclip.scale_durations([1000, 1000], None) == [1000, 1000]
