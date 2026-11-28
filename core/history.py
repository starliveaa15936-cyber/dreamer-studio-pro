# -*- coding: utf-8 -*-
"""
Dreamer Studio Pro — 全域多步復原／重做歷史堆疊（純後端，無 Qt 依賴）。
"""

import copy
import json
from typing import Any, Dict, List, Optional, Tuple


class UndoRedoStack:
    """輕量級快照型 Undo/Redo 堆疊，自動略過重複狀態並限制最大步數避免記憶體膨脹。"""

    def __init__(self, max_depth: int = 50):
        self._max_depth = max(5, int(max_depth))
        self._undo: List[Tuple[str, Dict[str, Any], str]] = []  # (label, state, fingerprint)
        self._redo: List[Tuple[str, Dict[str, Any], str]] = []

    @staticmethod
    def _fingerprint(state: Dict[str, Any]) -> str:
        try:
            return json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        except Exception:
            return repr(state)

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    @property
    def undo_label(self) -> str:
        return self._undo[-1][0] if self._undo else ""

    @property
    def redo_label(self) -> str:
        return self._redo[-1][0] if self._redo else ""

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def push(self, label: str, state: Dict[str, Any]) -> bool:
        """在操作執行前推入一份狀態快照；若與前一份完全相同則略過。"""
        fp = self._fingerprint(state)
        if self._undo and self._undo[-1][2] == fp:
            return False
        self._undo.append((str(label or "編輯"), copy.deepcopy(state), fp))
        if len(self._undo) > self._max_depth:
            self._undo.pop(0)
        self._redo.clear()
        return True

    def undo(self, current_state: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
        """還原上一步並將目前狀態推入 Redo 堆疊。"""
        if not self._undo:
            return None
        label, prev_state, _ = self._undo.pop()
        cur_fp = self._fingerprint(current_state)
        self._redo.append((label, copy.deepcopy(current_state), cur_fp))
        if len(self._redo) > self._max_depth:
            self._redo.pop(0)
        return label, copy.deepcopy(prev_state)

    def redo(self, current_state: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
        """重做剛復原的步驟並將目前狀態推回 Undo 堆疊。"""
        if not self._redo:
            return None
        label, next_state, _ = self._redo.pop()
        cur_fp = self._fingerprint(current_state)
        self._undo.append((label, copy.deepcopy(current_state), cur_fp))
        if len(self._undo) > self._max_depth:
            self._undo.pop(0)
        return label, copy.deepcopy(next_state)
