"""Pure-Python helpers that batch decoded-frame rows for the UI table."""

FRAMES_TABLE_MAX_ROWS = 1000
FRAMES_FLUSH_INTERVAL_MS = 150


def rows_to_drop(
    current_rows: int,
    new_rows: int,
    max_rows: int = FRAMES_TABLE_MAX_ROWS,
) -> int:
    """Return how many oldest rows must go so the table keeps at most max_rows."""
    return max(0, current_rows + new_rows - max_rows)


class FrameRowBatcher:
    """Collects rendered frame rows between UI flushes and caps table growth."""

    def __init__(self, max_rows: int = FRAMES_TABLE_MAX_ROWS) -> None:
        self.max_rows = max_rows
        self._pending: list = []

    def add(self, row) -> None:
        self._pending.append(row)

    def drain(self) -> list:
        rows, self._pending = self._pending, []
        return rows

    def clear(self) -> None:
        self._pending.clear()

    def __len__(self) -> int:
        return len(self._pending)

    def rows_to_drop(self, current_rows: int, pending_rows: int) -> int:
        return rows_to_drop(current_rows, pending_rows, self.max_rows)

    def trim_batch(self, rows: list) -> list:
        """Keep only the newest max_rows rows when a single batch is oversized."""
        if len(rows) > self.max_rows:
            return rows[-self.max_rows:]
        return rows
