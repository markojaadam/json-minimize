"""Reduce a JSON fixture while preserving a caller-defined failure predicate."""

from ._core import JSONValue, LimitExceeded, MinimizeResult, Termination, minimize

__all__ = ["JSONValue", "LimitExceeded", "MinimizeResult", "Termination", "minimize"]
