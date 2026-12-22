"""Delta-debugging style reduction of parsed JSON values."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias

JSONValue: TypeAlias = "bool | int | float | str | list[JSONValue] | dict[str, JSONValue] | None"
Termination: TypeAlias = Literal["completed", "budget_exhausted"]

# Hard nesting ceiling. ``json`` recurses once per level, and interpreters differ in
# whether and when they stop that, so depth is bounded here before anything recurses.
_DEPTH_CEILING = 500

_SURROGATE = re.compile("[\ud800-\udfff]")


class LimitExceeded(ValueError):
    """A documented hard limit was exceeded."""


class _BudgetExhausted(Exception):
    pass


@dataclass(frozen=True)
class MinimizeResult:
    """Outcome of :func:`minimize`."""

    value: JSONValue
    attempts: int
    predicate_errors: int
    initial_nodes: int
    final_nodes: int
    initial_bytes: int
    final_bytes: int
    termination: Termination

    def to_dict(self) -> dict[str, Any]:
        """Return the report as a JSON-compatible dict with a private copy of ``value``."""
        return {
            "schema_version": 1,
            "tool": "json-minimize",
            "value": _copy(self.value, None),
            "attempts": self.attempts,
            "predicate_errors": self.predicate_errors,
            "initial_nodes": self.initial_nodes,
            "final_nodes": self.final_nodes,
            "initial_bytes": self.initial_bytes,
            "final_bytes": self.final_bytes,
            "termination": self.termination,
        }

    def to_json(self) -> str:
        """Return the report as JSON text with sorted keys."""
        text = json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
        )
        # Lone surrogates cannot be encoded as UTF-8, so they are written as JSON escapes.
        return _SURROGATE.sub(lambda match: f"\\u{ord(match[0]):04x}", text)


def _copy(value: Any, max_depth: int | None) -> Any:
    """Validate ``value`` and deep copy it into plain built-in types, without recursion.

    The walk is depth-first, so a cyclic structure reaches ``max_depth`` and stops.
    """
    holder: list[Any] = [None]
    stack: list[tuple[Any, Any, Any, int]] = [(holder, 0, value, 0)]
    while stack:
        parent, key, item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            depth += 1
            if max_depth is not None and depth > max_depth:
                raise LimitExceeded(f"data is nested deeper than the limit of {max_depth} levels")
            children: list[tuple[Any, Any]]
            copied: Any
            if isinstance(item, dict):
                children = []
                copied = {}
                for child_key, child in item.items():
                    if not isinstance(child_key, str):
                        raise TypeError("object keys must be str")
                    plain_key = str.__str__(child_key)
                    copied[plain_key] = None  # reserve the position to keep member order
                    children.append((plain_key, child))
            else:
                copied = [None] * len(item)
                children = list(enumerate(item))
            parent[key] = copied
            stack.extend((copied, k, child, depth) for k, child in reversed(children))
        elif item is None or isinstance(item, bool):
            parent[key] = item
        elif isinstance(item, str):
            parent[key] = str.__str__(item)
        elif isinstance(item, int):
            parent[key] = int.__int__(item)
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise ValueError("floats must be finite")
            parent[key] = float.__float__(item)
        else:
            raise TypeError("data contains a value that is not JSON-compatible")
    return holder[0]


def _encode(value: Any) -> bytes:
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8", "surrogatepass")


def _slots(holder: list[Any]) -> Iterator[tuple[Any, Any]]:
    """Yield ``(parent, key)`` for every value, in pre-order.

    Children are listed after the consumer has handled their parent, so the consumer
    may shrink the value it was just given.
    """
    stack: list[tuple[Any, Any]] = [(holder, 0)]
    while stack:
        parent, key = stack.pop()
        yield parent, key
        item = parent[key]
        if isinstance(item, dict):
            stack.extend((item, k) for k in reversed(list(item)))
        elif isinstance(item, list):
            stack.extend((item, i) for i in reversed(range(len(item))))


def _count_nodes(value: Any) -> int:
    return sum(1 for _ in _slots([value]))


def _simplified(item: Any) -> tuple[bool, Any]:
    """Return whether a scalar has a simpler value of the same type, and that value."""
    if isinstance(item, bool):
        return item, False
    if isinstance(item, str):
        return item != "", ""
    if isinstance(item, int):
        return item != 0, 0
    if isinstance(item, float):
        return item != 0.0, 0.0
    return False, None


class _Reducer:
    def __init__(
        self, value: Any, predicate: Callable[[JSONValue], bool], max_attempts: int
    ) -> None:
        self.holder: list[Any] = [value]
        self.predicate = predicate
        self.max_attempts = max_attempts
        self.attempts = 0
        self.errors = 0
        self.cache: dict[bytes, bool] = {}

    def check_original(self, encoded: bytes) -> None:
        self.attempts = 1
        if not self.predicate(_copy(self.holder[0], None)):
            raise ValueError("predicate is not true for the original data")
        self.cache[hashlib.sha256(encoded).digest()] = True

    def reproduces(self) -> bool:
        """Test the current document, using the cache when it was tried before."""
        key = hashlib.sha256(_encode(self.holder[0])).digest()
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        if self.attempts >= self.max_attempts:
            raise _BudgetExhausted
        self.attempts += 1
        candidate = _copy(self.holder[0], None)
        try:
            result = bool(self.predicate(candidate))
        except Exception:
            self.errors += 1
            result = False
        self.cache[key] = result
        return result

    def remove_chunks(self, container: dict[str, Any] | list[Any]) -> bool:
        """ddmin-style removal of contiguous members or elements, editing in place."""
        changed = False
        size = max(len(container) // 2, 1)
        while True:
            start = 0
            rejected = False  # whether the chunk just before ``start`` could not be removed
            while start < len(container):
                # Removing either of two equal neighbouring chunks of a list gives the same
                # document. Skip it here: serializing each repeat just to find it in the
                # cache would be quadratic, and ``max_attempts`` does not bound cache hits.
                if (
                    rejected
                    and isinstance(container, list)
                    and _encode(container[start - size : start])
                    == _encode(container[start : start + size])
                ):
                    start += size
                    continue
                before: Any
                if isinstance(container, dict):
                    before = dict(container)
                    for name in list(container)[start : start + size]:
                        del container[name]
                else:
                    before = list(container)
                    del container[start : start + size]
                accepted = False
                try:
                    accepted = self.reproduces()
                finally:
                    if not accepted:
                        container.clear()
                        if isinstance(container, dict):
                            container.update(before)
                        else:
                            container.extend(before)
                rejected = not accepted
                if accepted:
                    changed = True
                else:
                    start += size
            if size == 1:
                return changed
            size //= 2

    def simplify(self) -> bool:
        changed = False
        for parent, key in _slots(self.holder):
            before = parent[key]
            applicable, simpler = _simplified(before)
            if not applicable:
                continue
            parent[key] = simpler
            accepted = False
            try:
                accepted = self.reproduces()
            finally:
                if not accepted:
                    parent[key] = before
            changed = changed or accepted
        return changed

    def run(self, simplify_scalars: bool) -> Termination:
        # Every accepted change removes a node or turns a scalar into its simplest
        # value without adding nodes, so the loop terminates.
        try:
            changed = True
            while changed:
                changed = False
                for parent, key in _slots(self.holder):
                    item = parent[key]
                    if isinstance(item, (dict, list)) and self.remove_chunks(item):
                        changed = True
                if simplify_scalars and self.simplify():
                    changed = True
        except _BudgetExhausted:
            return "budget_exhausted"
        return "completed"


def _check_int(name: str, number: object) -> None:
    if isinstance(number, bool) or not isinstance(number, int):
        raise TypeError(f"{name} must be an int")
    if number < 1:
        raise ValueError(f"{name} must be at least 1")


def minimize(
    data: JSONValue,
    predicate: Callable[[JSONValue], bool],
    *,
    max_attempts: int = 1000,
    simplify_scalars: bool = True,
    max_depth: int = 200,
) -> MinimizeResult:
    """Reduce ``data`` while ``predicate`` stays true.

    ``predicate`` is called with a fresh deep copy each time and should be
    deterministic. No time limit is applied to it. The result is not guaranteed to be
    globally minimal.

    Raises ``TypeError`` or ``ValueError`` for invalid arguments or data,
    ``LimitExceeded`` if containers nest deeper than ``max_depth`` or 500 levels
    (whichever is smaller), and
    ``ValueError`` if the predicate is false for the original data. An exception from
    that first predicate call propagates; later ``Exception`` subclasses count as
    "not reproducing".
    """
    if not callable(predicate):
        raise TypeError("predicate must be callable")
    _check_int("max_attempts", max_attempts)
    _check_int("max_depth", max_depth)
    if not isinstance(simplify_scalars, bool):
        raise TypeError("simplify_scalars must be a bool")
    value = _copy(data, min(max_depth, _DEPTH_CEILING))
    try:
        encoded = _encode(value)
    except RecursionError:
        raise LimitExceeded("data is nested too deeply for the Python recursion limit") from None
    initial_nodes = _count_nodes(value)
    reducer = _Reducer(value, predicate, max_attempts)
    reducer.check_original(encoded)
    termination = reducer.run(simplify_scalars)
    final = reducer.holder[0]
    return MinimizeResult(
        value=final,
        attempts=reducer.attempts,
        predicate_errors=reducer.errors,
        initial_nodes=initial_nodes,
        final_nodes=_count_nodes(final),
        initial_bytes=len(encoded),
        final_bytes=len(_encode(final)),
        termination=termination,
    )
