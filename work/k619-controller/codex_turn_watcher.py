"""Read-only detection of newly started local Codex turns.

The watcher reads only lifecycle log metadata and extracts the opaque turn ID.
It never reads prompts, responses, transcripts, or other conversation content.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from collections import deque
from pathlib import Path
from typing import Callable


TURN_ID_PATTERN = re.compile(r"\bturn\.id=([0-9a-fA-F-]{36})\b")


def default_logs_path() -> Path:
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    return codex_home / "logs_2.sqlite"


def extract_turn_id(log_body: str | None) -> str | None:
    if not log_body or 'codex.op="user_input"' not in log_body:
        return None
    match = TURN_ID_PATTERN.search(log_body)
    return match.group(1).lower() if match else None


class CodexTurnWatcher:
    def __init__(
        self,
        on_turn_start: Callable[[str], None],
        database_path: Path | None = None,
        poll_interval: float = 0.10,
    ) -> None:
        self.on_turn_start = on_turn_start
        self.database_path = database_path or default_logs_path()
        self.poll_interval = max(0.05, poll_interval)
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.thread: threading.Thread | None = None
        self.cursor = 0
        self.seen_order: deque[str] = deque(maxlen=256)
        self.seen_turn_ids: set[str] = set()

    def start(self) -> None:
        self.thread = threading.Thread(target=self._run, name="K619CodexTurns", daemon=True)
        self.thread.start()
        self.ready.wait(timeout=3.0)

    def stop(self) -> None:
        self.stop_event.set()

    def join(self, timeout: float | None = None) -> None:
        if self.thread is not None:
            self.thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _remember(self, turn_id: str) -> bool:
        if turn_id in self.seen_turn_ids:
            return False
        if len(self.seen_order) == self.seen_order.maxlen:
            oldest = self.seen_order.popleft()
            self.seen_turn_ids.discard(oldest)
        self.seen_order.append(turn_id)
        self.seen_turn_ids.add(turn_id)
        return True

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path.as_uri() + "?mode=ro",
            uri=True,
            timeout=1.0,
        )
        connection.execute("PRAGMA query_only = ON")
        return connection

    def _initialize_cursor(self, connection: sqlite3.Connection) -> None:
        row = connection.execute("SELECT COALESCE(MAX(id), 0) FROM logs").fetchone()
        self.cursor = int(row[0]) if row else 0
        recent = connection.execute(
            "SELECT feedback_log_body FROM logs "
            "WHERE target = 'feedback_tags' ORDER BY id DESC LIMIT 1000"
        )
        for (body,) in recent:
            turn_id = extract_turn_id(body)
            if turn_id:
                self._remember(turn_id)

    def _poll(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT id, feedback_log_body FROM logs "
            "WHERE id > ? AND target = 'feedback_tags' ORDER BY id LIMIT 500",
            (self.cursor,),
        ).fetchall()
        for log_id, body in rows:
            self.cursor = max(self.cursor, int(log_id))
            turn_id = extract_turn_id(body)
            if turn_id and self._remember(turn_id):
                self.on_turn_start(turn_id)

    def _run(self) -> None:
        connection: sqlite3.Connection | None = None
        initialized = False
        reported_error: str | None = None
        try:
            while not self.stop_event.is_set():
                try:
                    if connection is None:
                        connection = self._connect()
                        self._initialize_cursor(connection)
                        initialized = True
                        self.ready.set()
                    self._poll(connection)
                    reported_error = None
                except (OSError, sqlite3.Error) as error:
                    message = str(error)
                    if message != reported_error:
                        logging.warning("Codex turn watcher is waiting for its log database: %s", error)
                        reported_error = message
                    if connection is not None:
                        connection.close()
                        connection = None
                self.stop_event.wait(self.poll_interval if connection is not None else 1.0)
        finally:
            if connection is not None:
                connection.close()
            if not initialized:
                self.ready.set()
