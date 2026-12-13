"""Run the test_* functions of the given test files without pytest (the psdb env has none). Usage: python hpc/tests/run_all.py FILE..."""
import importlib.util
import sys
import traceback
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
fail = 0
for f in sys.argv[1:]:
    spec = importlib.util.spec_from_file_location(Path(f).stem, f)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        print(f"{f}: IMPORT FAILED\n{traceback.format_exc(limit=2)}")
        fail += 1
        continue
    names = [n for n in dir(mod) if n.startswith("test_") and callable(getattr(mod, n))]
    bad = []
    for n in names:
        try:
            getattr(mod, n)()
        except Exception as e:
            bad.append(f"{n}: {type(e).__name__} {str(e)[:200]}")
    fail += len(bad)
    print(f"{f}: {len(names) - len(bad)}/{len(names)} pass" + "".join(f"\n   FAIL {b}" for b in bad))
sys.exit(1 if fail else 0)
