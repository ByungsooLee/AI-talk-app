"""Repository interface — SQLite now, Supabase-swappable later."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional


class Repository(ABC):
    @abstractmethod
    def execute(self, sql: str, params: tuple | list = ()) -> Any:
        ...

    @abstractmethod
    def fetchone(self, sql: str, params: tuple | list = ()) -> Optional[dict]:
        ...

    @abstractmethod
    def fetchall(self, sql: str, params: tuple | list = ()) -> list[dict]:
        ...

    @abstractmethod
    def with_transaction(self, fn):
        """Run fn(repo) inside a transaction with exclusive locking semantics."""
        ...

    @abstractmethod
    def close(self) -> None:
        ...
