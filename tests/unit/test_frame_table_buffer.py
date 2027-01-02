from tetraear.ui.frame_table_buffer import (
    FRAMES_TABLE_MAX_ROWS,
    FrameRowBatcher,
    rows_to_drop,
)


class TestRowsToDrop:
    def test_no_drop_below_cap(self):
        assert rows_to_drop(0, 10, 100) == 0
        assert rows_to_drop(90, 10, 100) == 0

    def test_drops_oldest_rows_above_cap(self):
        assert rows_to_drop(95, 10, 100) == 5
        assert rows_to_drop(100, 33, 100) == 33

    def test_negative_counts_never_drop(self):
        assert rows_to_drop(0, 0, 100) == 0


class TestFrameRowBatcher:
    def test_add_and_drain(self):
        batcher = FrameRowBatcher(max_rows=5)
        batcher.add(["a"])
        batcher.add(["b"])
        assert len(batcher) == 2
        assert batcher.drain() == [["a"], ["b"]]
        assert batcher.drain() == []

    def test_clear_discards_pending(self):
        batcher = FrameRowBatcher(max_rows=5)
        batcher.add(["a"])
        batcher.clear()
        assert len(batcher) == 0
        assert batcher.drain() == []

    def test_rows_to_drop_uses_configured_cap(self):
        batcher = FrameRowBatcher(max_rows=10)
        assert batcher.rows_to_drop(8, 4) == 2

    def test_trim_batch_keeps_newest_rows(self):
        batcher = FrameRowBatcher(max_rows=3)
        batch = [[i] for i in range(2, 9)]
        assert batcher.trim_batch(batch) == [[6], [7], [8]]

    def test_trim_batch_leaves_small_batch_untouched(self):
        batcher = FrameRowBatcher(max_rows=3)
        batch = [["only"]]
        assert batcher.trim_batch(batch) is batch

    def test_default_cap(self):
        assert FrameRowBatcher().max_rows == FRAMES_TABLE_MAX_ROWS
