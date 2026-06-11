#!/usr/bin/env python3
"""Connection-standard ports check for the app-prompts-proposal organ.

Asserts the three things the connection standard (orchestrator CONNECTORS.md)
requires of every organ that declares a ``ports.json``:

  1. ``ports.json`` parses and has the ``{inputs:[{name,type,required}],
     outputs:[{name,type}]}`` shape.
  2. Every ``type`` named in ports.json exists in the type vocabulary
     (``types.json``).
  3. ``decide()`` actually reads every declared input name from ``state`` and
     writes exactly the declared output names under ``output`` — no undeclared
     reads, no undeclared writes, nothing declared-but-unused.

The organ is a multi-stage (op-dispatch) decider, so:
  - INPUTS are checked statically: the set of ``state.get("<literal>")`` keys in
    organ.py must EQUAL the declared input names (a stage uses a subset; the
    union across stages is the full declared set).
  - OUTPUTS are checked dynamically: the union of ``result["output"]`` keys over
    every sample plus empty state plus a fail-safe stage must EQUAL the declared
    output names (both keys are written on every branch, including fail-safe).

Stdlib only. Exits non-zero on any violation so CI goes RED.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent


def _fail(msg: str) -> None:
    print(f"::error::{msg}")
    sys.exit(1)


def load_json(name: str):
    p = HERE / name
    if not p.exists():
        _fail(f"missing {name}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        _fail(f"{name} is not valid JSON: {e}")


def check_shape(ports) -> tuple[list, list]:
    if not isinstance(ports, dict):
        _fail("ports.json top-level is not an object")
    for key in ("inputs", "outputs"):
        if key not in ports or not isinstance(ports[key], list):
            _fail(f"ports.json missing list '{key}'")
    for port in ports["inputs"]:
        if not isinstance(port, dict) or "name" not in port or "type" not in port:
            _fail(f"input port malformed (need name+type): {port!r}")
        if "required" not in port or not isinstance(port["required"], bool):
            _fail(f"input port '{port.get('name')}' needs a boolean 'required'")
    for port in ports["outputs"]:
        if not isinstance(port, dict) or "name" not in port or "type" not in port:
            _fail(f"output port malformed (need name+type): {port!r}")
    return ports["inputs"], ports["outputs"]


def check_vocabulary(inputs, outputs, vocab) -> None:
    valid = {k for k in vocab.keys() if not k.startswith("_")}
    for port in list(inputs) + list(outputs):
        if port["type"] not in valid:
            _fail(
                f"port '{port['name']}' uses type '{port['type']}' which is not "
                f"in the type vocabulary {sorted(valid)}"
            )


def state_get_literals(source: str) -> set[str]:
    """Every string literal X in a `state.get("X"...)` call within organ.py."""
    tree = ast.parse(source)
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "state"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            found.add(node.args[0].value)
    return found


def check_inputs_read(inputs) -> None:
    declared = {p["name"] for p in inputs}
    read = state_get_literals((HERE / "organ.py").read_text(encoding="utf-8"))
    missing = declared - read
    extra = read - declared
    if missing:
        _fail(f"declared inputs never read from state via state.get(...): {sorted(missing)}")
    if extra:
        _fail(f"state.get(...) reads keys not declared as inputs in ports.json: {sorted(extra)}")
    print(f"✓ inputs: decide() reads exactly the {len(declared)} declared state keys")


def check_outputs_written(outputs) -> None:
    import organ  # noqa: E402

    declared = {p["name"] for p in outputs}
    payloads = [{"state": {}}]
    for sample in sorted((HERE / "samples").glob("*.json")):
        payloads.append(json.loads(sample.read_text(encoding="utf-8")))
    # plus an explicit unknown-stage fail-safe path
    payloads.append({"state": {"stage": "__nonexistent__"}})

    seen: set[str] = set()
    for payload in payloads:
        result = organ.run_organ(payload)
        out = result.get("output")
        if not isinstance(out, dict):
            _fail(f"decide() output is not a dict for payload {payload!r}")
        seen |= set(out.keys())

    missing = declared - seen
    extra = seen - declared
    if missing:
        _fail(f"declared outputs never written under output: {sorted(missing)}")
    if extra:
        _fail(f"output dict carries keys not declared in ports.json: {sorted(extra)}")
    print(f"✓ outputs: decide() writes exactly the {len(declared)} declared output keys")


def main() -> int:
    ports = load_json("ports.json")
    vocab = load_json("types.json")
    inputs, outputs = check_shape(ports)
    check_vocabulary(inputs, outputs, vocab)
    print("✓ ports.json parses and every type exists in the vocabulary")
    check_inputs_read(inputs)
    check_outputs_written(outputs)
    print("✓ ports contract OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
