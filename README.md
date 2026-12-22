# json-minimize

Reduce a JSON fixture while preserving a caller-defined failure predicate.

You have a large JSON document that triggers a bug and want a small one that still
triggers it. `minimize` removes object members and array elements, and simplifies
scalar values, for as long as your Python predicate stays true.

Status: pre-release. Python 3.11 or newer, no runtime dependencies.

## Install

    pip install json-minimize

## Quickstart

```python
from json_minimize import minimize

data = {
    "users": [{"id": 1, "role": "user"}, {"id": 2, "role": "admin", "tags": ["x"]}],
    "meta": {"v": 1},
}


def still_fails(doc):
    return any(user.get("role") == "admin" for user in doc["users"])


result = minimize(data, still_fails)
assert result.value == {"users": [{"role": "admin"}]}
assert result.termination == "completed"
```

## API

    minimize(data, predicate, *, max_attempts=1000, simplify_scalars=True, max_depth=200)

- `data`: `dict` with `str` keys, `list`, `str`, `int`, finite `float`, `bool` or `None`.
  It is not modified. Subclasses of these types are converted to the plain type.
- `predicate`: returns a truthy value while the document still shows the failure. It
  always receives a fresh deep copy, so it may mutate its argument. It should be
  deterministic; otherwise the result may not satisfy it.
- `max_attempts`: maximum number of predicate calls, including the check of the original.
- `simplify_scalars`: also try non-empty string to `""`, non-zero integer to `0`,
  non-zero float to `0.0` and `true` to `false`. A value never changes JSON type, and
  object keys are never rewritten.
- `max_depth`: maximum container nesting. `[]` has depth 1, a scalar has depth 0. There is a
  hard ceiling of 500 levels; a larger `max_depth` is accepted but does not raise it.

Errors:

- Invalid arguments or data raise `TypeError` or `ValueError`.
- Data nested deeper than `max_depth` or 500 levels, whichever is smaller, raises
  `LimitExceeded` (a `ValueError`). This includes cyclic structures.
- If the predicate is false for the original data, `ValueError` is raised. An exception
  raised by that first call propagates.
- Later `Exception`s from the predicate count as "not reproducing" and are tallied in
  `predicate_errors`. Make sure a bug in the predicate itself does not hide there.
  `KeyboardInterrupt` and other non-`Exception` errors propagate.

## Report fields

`minimize` returns a frozen `MinimizeResult` with `to_dict()` and `to_json()`. The report
also carries `schema_version` (1) and `tool`. It contains no ratios, so no field has a
denominator.

| Field | Meaning |
| --- | --- |
| `value` | The reduced document. |
| `attempts` | Predicate calls made, including the check of the original. |
| `predicate_errors` | Calls that raised an `Exception`. |
| `initial_nodes`, `final_nodes` | Number of values, containers and scalars, before and after. |
| `initial_bytes`, `final_bytes` | UTF-8 length of the compact JSON before and after. A lone surrogate counts as 3 bytes. |
| `termination` | `completed` or `budget_exhausted`. |

`to_json()` sorts all object keys, including those inside `value`. If your failure depends
on member order, save `result.value` yourself:
`json.dumps(result.value, ensure_ascii=False)`.

## How it works, complexity and limits

Each pass visits every object and array from the top down and tries removing contiguous
chunks of its members, starting with half and halving down to single ones. It then tries
the scalar simplifications. Passes repeat until one changes nothing or the budget ends.

- With `completed`, removing any single member or element of `value` no longer reproduces.
- With `budget_exhausted`, `value` is the best reduction found so far and still reproduces.
- A candidate already tried is not passed to the predicate again and costs no attempt.
- There are at most `max_attempts` predicate calls, each with a copy proportional to the
  document size. Cached candidates still cost time to serialize.
- Objects that are referenced several times in `data` are expanded into separate copies.
- Python's `json` module recurses once per nesting level, hence the 500-level ceiling. If
  you call `minimize` with little recursion headroom left and Python raises
  `RecursionError` while the input is first serialized, it is reported as `LimitExceeded`.
  Threads with a very small custom stack size are not supported.

## Limitations

- No global minimality: a smaller reproducing document may exist.
- No command-line interface.
- The library executes nothing but your predicate.
- No time limit is applied to the predicate. A predicate that hangs, hangs `minimize`.

## Alternatives

- `picire` / `picireny`: general and grammar-based delta debugging, driven by an external
  tester or an ANTLR grammar.
- `shrinkray`: a general-purpose reducer.
- Hypothesis: shrinks data that Hypothesis itself generated.

`json-minimize` works on already parsed Python JSON values, takes a Python callable as the
predicate and has no dependencies.

## License

MIT
