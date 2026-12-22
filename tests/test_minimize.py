import copy
import json
import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import json_minimize
from json_minimize import LimitExceeded, MinimizeResult, minimize

EXAMPLE: Any = {
    "users": [{"id": 1, "role": "user"}, {"id": 2, "role": "admin", "tags": ["x"]}],
    "meta": {"v": 1},
}


def has_admin(doc: Any) -> bool:
    return any(u.get("role") == "admin" for u in doc["users"])


def compact(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def single_removals(value: Any) -> Iterator[Any]:
    """Every document obtained by removing exactly one member or element."""
    if isinstance(value, dict):
        for key in value:
            yield {k: v for k, v in value.items() if k != key}
        for key, child in value.items():
            for reduced in single_removals(child):
                yield {**value, key: reduced}
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield [*value[:i], *value[i + 1 :]]
            for reduced in single_removals(child):
                yield [*value[:i], reduced, *value[i + 1 :]]


def test_ac01_example() -> None:
    data = copy.deepcopy(EXAMPLE)
    result = minimize(data, has_admin)
    assert result.value == {"users": [{"role": "admin"}]}
    assert data == EXAMPLE
    assert result.termination == "completed"
    assert result.initial_nodes == 12
    assert result.final_nodes == 4
    assert result.initial_bytes == len(compact(EXAMPLE))
    assert result.final_bytes == len(compact(result.value))


def test_ac02_buried_record() -> None:
    records = [{"id": i, "ok": True} for i in range(200)]
    records[137] = {"id": 137, "ok": False}
    data: Any = {"a": {"b": {"records": records}}, "noise": [1, 2, 3]}

    def bad(doc: Any) -> bool:
        return any(r.get("ok") is False for r in doc["a"]["b"]["records"])

    result = minimize(data, bad)
    assert result.value == {"a": {"b": {"records": [{"ok": False}]}}}
    assert result.termination == "completed"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"a": 1, "b": [2], "c": 3}, {}),
        ([1, [2, 3], {"a": 4}, 5, 6], []),
        ("text", ""),
        (17, 0),
        (-2.5, 0.0),
        (True, False),
        (None, None),
        ({}, {}),
        ([], []),
        ("", ""),
    ],
)
def test_ac03_empty_containers_and_root_scalars(data: Any, expected: Any) -> None:
    result = minimize(data, lambda _: True)
    assert result.value == expected
    assert type(result.value) is type(expected)
    assert result.termination == "completed"


def test_ac04_predicate_errors_are_counted() -> None:
    def fragile(doc: Any) -> bool:
        return bool(doc["keep"] == 1 and doc["other"] is not None)

    result = minimize({"other": [1, 2], "keep": 1, "drop": 3}, fragile)
    assert result.predicate_errors > 0
    assert fragile(result.value)
    assert result.value == {"other": [], "keep": 1}


def test_ac05_budget() -> None:
    one = minimize(EXAMPLE, has_admin, max_attempts=1)
    assert one.value == EXAMPLE
    assert (one.attempts, one.termination) == (1, "budget_exhausted")
    calls = 0

    def counting(doc: Any) -> bool:
        nonlocal calls
        calls += 1
        return has_admin(doc)

    partial = minimize(EXAMPLE, counting, max_attempts=4)
    assert partial.termination == "budget_exhausted"
    assert partial.attempts == calls == 4
    assert has_admin(partial.value)
    assert 4 < partial.final_nodes < partial.initial_nodes


def test_ac05_every_budget_returns_a_reproducing_value() -> None:
    full = minimize(EXAMPLE, has_admin)
    for budget in range(1, full.attempts + 1):
        result = minimize(EXAMPLE, has_admin, max_attempts=budget)
        assert has_admin(result.value)
        assert result.attempts <= budget
    assert minimize(EXAMPLE, has_admin, max_attempts=full.attempts) == full


def test_ac06_invalid_input() -> None:
    cycle: list[Any] = []
    cycle.append(cycle)
    wide: dict[str, Any] = {}
    wide.update(a=wide, b=wide)
    with pytest.raises(ValueError, match="original"):
        minimize([1], lambda _: False)
    for bad in (math.nan, math.inf, [-math.inf]):
        with pytest.raises(ValueError, match="finite"):
            minimize(bad, lambda _: True)
    for wrong_type in ({1: 2}, (1,), {"a": {1}}, b"x", object()):
        with pytest.raises(TypeError):
            minimize(wrong_type, lambda _: True)  # type: ignore[arg-type]
    for cyclic in (cycle, wide):
        with pytest.raises(LimitExceeded):
            minimize(cyclic, lambda _: True)


@pytest.mark.parametrize(
    ("data", "needles"),
    [
        ({"a": [1, 2, {"b": 7, "c": [7, 8]}], "d": 9}, {"7", "9"}),
        ([[i, {"k": i}] for i in range(20)], {"3", "11", "19"}),
        ({f"k{i}": {"v": [i, i + 1]} for i in range(12)}, {"5"}),
    ],
)
def test_ac07_one_removal_minimality(data: Any, needles: set[str]) -> None:
    def contains_all(doc: Any) -> bool:
        return needles <= set(re.findall(r"(?<![\w])\d+(?!\w)", compact(doc)))

    result = minimize(data, contains_all, simplify_scalars=False)
    assert result.termination == "completed"
    assert contains_all(result.value)
    assert not any(contains_all(candidate) for candidate in single_removals(result.value))


def test_ac07_non_monotonic_predicate_needs_another_pass() -> None:
    def pred(doc: Any) -> bool:
        # "b" may only go once the nested list is empty, which happens later in the pass.
        return "a" in doc and ("b" in doc or doc["a"] == [])

    result = minimize({"a": [1, 2], "b": 0}, pred)
    assert result.value == {"a": []}
    assert not any(pred(c) for c in single_removals(result.value) if "a" in c)


def test_ac08_determinism_and_mutation() -> None:
    def mutating(doc: Any) -> bool:
        found = has_admin(doc)
        doc["users"].clear()
        doc["junk"] = 1
        return found

    first = minimize(EXAMPLE, mutating)
    second = minimize(EXAMPLE, mutating)
    assert first.to_json() == second.to_json() == minimize(EXAMPLE, has_admin).to_json()


def test_first_call_exception_propagates() -> None:
    with pytest.raises(KeyError):
        minimize({}, has_admin)


@pytest.mark.parametrize("on_call", [1, 3])
def test_base_exceptions_propagate(on_call: int) -> None:
    calls = 0

    def interrupt(_: Any) -> bool:
        nonlocal calls
        calls += 1
        if calls == on_call:
            raise KeyboardInterrupt
        return True

    with pytest.raises(KeyboardInterrupt):
        minimize([1, 2, 3], interrupt)


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"max_attempts": 0}, ValueError),
        ({"max_attempts": True}, TypeError),
        ({"max_attempts": 1.5}, TypeError),
        ({"max_depth": 0}, ValueError),
        ({"max_depth": "3"}, TypeError),
        ({"simplify_scalars": 1}, TypeError),
    ],
)
def test_invalid_arguments(kwargs: dict[str, Any], error: type[Exception]) -> None:
    def never(_: Any) -> bool:
        raise AssertionError("must not be called")

    with pytest.raises(error):
        minimize([1], never, **kwargs)


def test_predicate_must_be_callable() -> None:
    with pytest.raises(TypeError):
        minimize([1], None)  # type: ignore[arg-type]


def test_depth_limit() -> None:
    assert minimize([[1]], lambda _: True, max_depth=2).value == []
    with pytest.raises(LimitExceeded):
        minimize([[[]]], lambda _: True, max_depth=2)
    assert minimize(5, lambda _: True, max_depth=1).value == 0
    deep: Any = []
    for _ in range(50_000):
        deep = [deep]
    with pytest.raises(LimitExceeded):
        minimize(deep, lambda _: True, max_depth=100_000)


@pytest.mark.parametrize("max_depth", [500, 100_000])
def test_depth_ceiling(max_depth: int) -> None:
    deep: Any = 1
    for _ in range(500):
        deep = [deep]
    text = compact(deep)
    result = minimize(deep, lambda d: compact(d) == text, max_depth=max_depth)
    assert result.final_bytes == len(text)
    assert json.loads(result.to_json())["value"] == deep
    with pytest.raises(LimitExceeded):
        minimize([deep], lambda _: True, max_depth=max_depth)


def test_recursion_error_on_input_becomes_limit_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_headroom(_: Any) -> bytes:
        raise RecursionError

    monkeypatch.setattr("json_minimize._core._encode", no_headroom)
    with pytest.raises(LimitExceeded):
        minimize([1], lambda _: True)


def test_types_are_never_changed() -> None:
    data: Any = [1, 1.0, True]

    def same_types(doc: Any) -> bool:
        return [type(x) for x in doc] == [int, float, bool]

    result = minimize(data, same_types)
    assert compact(result.value) == "[0,0.0,false]"
    assert compact(minimize(data, same_types, simplify_scalars=False).value) == compact(data)


def test_cache_saves_attempts_and_distinguishes_member_order() -> None:
    seen: list[str] = []

    def pred(doc: Any) -> bool:
        seen.append(compact(doc))
        return len(doc) == 4

    minimize([0, 0, 0, 0], pred)
    assert len(seen) == len(set(seen))
    result = minimize({"z": 1, "a": 2}, lambda d: list(d) == ["z", "a"])  # type: ignore[arg-type]
    assert compact(result.value) == '{"z":0,"a":0}'


@pytest.mark.parametrize("element", [0, {"a": 1}])
def test_repeated_elements_are_not_serialized_once_each(
    element: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    encode = json_minimize._core._encode
    encoded = 0

    def counting(value: Any) -> bytes:
        nonlocal encoded
        result = encode(value)
        encoded += len(result)
        return result

    monkeypatch.setattr("json_minimize._core._encode", counting)
    size = 2000
    result = minimize(
        [element] * size, lambda d: len(d) == size, max_attempts=50, simplify_scalars=False
    )
    # Without skipping repeats this is about ``size`` full serializations.
    assert encoded < 100 * result.initial_bytes


def test_equal_chunks_are_not_skipped_after_an_accepted_removal() -> None:
    result = minimize([1, 1, 1, 1, 1, 1], lambda d: len(d) >= 3, simplify_scalars=False)
    assert result.value == [1, 1, 1]


def test_chunks_that_differ_only_in_type_are_not_skipped() -> None:
    def pred(doc: Any) -> bool:
        return compact(doc) in ("[1,true,1.0]", "[1,1.0]")

    result = minimize([1, True, 1.0], pred, simplify_scalars=False)
    assert compact(result.value) == "[1,1.0]"


def test_lone_surrogate_and_non_ascii() -> None:
    data: Any = json.loads('["\\ud800", "é"]')
    result = minimize(data, lambda d: d == data)
    assert result.final_bytes == len('["",""]') + 3 + 2
    text = result.to_json()
    text.encode("utf-8")
    assert json.loads(text)["value"] == data


def test_report_shape_and_copies() -> None:
    result = minimize(EXAMPLE, has_admin)
    report = result.to_dict()
    assert list(report)[:2] == ["schema_version", "tool"]
    assert (report["schema_version"], report["tool"]) == (1, "json-minimize")
    assert json.loads(result.to_json()) == report
    report["value"]["users"].clear()
    assert result.value == {"users": [{"role": "admin"}]}
    assert isinstance(result, MinimizeResult)


def test_public_api() -> None:
    assert set(json_minimize.__all__) == {
        "JSONValue",
        "LimitExceeded",
        "MinimizeResult",
        "Termination",
        "minimize",
    }


def test_readme_quickstart() -> None:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", readme, re.DOTALL)
    assert blocks
    for block in blocks:
        exec(compile(block, "README.md", "exec"), {})
