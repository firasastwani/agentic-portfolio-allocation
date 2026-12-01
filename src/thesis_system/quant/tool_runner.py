"""Sandbox entrypoint for a saved quant tool. This file is host-owned infrastructure."""

import importlib.util
import json
import sys
from pathlib import Path


def main() -> None:
    module_path, payload_path = map(Path, sys.argv[1:3])
    spec = importlib.util.spec_from_file_location("saved_quant_tool", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load saved quant tool")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    run = getattr(module, "run", None)
    if not callable(run):
        raise RuntimeError("Saved quant tool must expose run(payload)")
    result = run(json.loads(payload_path.read_text()))
    if not isinstance(result, dict):
        raise RuntimeError("Saved quant tool run(payload) must return an object")
    print(json.dumps(result, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
