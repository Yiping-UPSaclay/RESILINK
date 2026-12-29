"""One long operation, in a process of its own (started by :mod:`resilink_web.jobs`, never by hand).

It reads what to do from its input, calls the operation through the registry like everyone else, so the call is checked and
recorded, and writes one JSON line for each step, then its answer or its problem.
"""

from __future__ import annotations

import getpass
import json
import sys
from pathlib import Path
from typing import Any

from resilink.domain.vocab import Tier
from resilink.ops import REGISTRY, OpDenied, call, load_builtin_ops
from resilink.ops.recording import make_context

NO_QUOTA = 10**12  # the person was shown how long it takes, and chose to compute


def main() -> None:
    lines, sys.stdout = sys.stdout, sys.stderr  # whatever else is printed does not mix with the lines

    def say(**what: Any) -> None:
        print(json.dumps(what), file=lines, flush=True)

    asked = json.loads(sys.stdin.readline())
    load_builtin_ops()
    ctx = make_context(f"human:{getpass.getuser()}", tier=Tier.parse(asked["tier"]), max_cascade_simulations=NO_QUOTA,
                       autonomy=REGISTRY.get(asked["op"]).side_effect, data=Path(asked["data"]) if asked["data"] else None)
    ctx.extras["tell"] = lambda step: say(step=step)
    try:
        out = call(asked["op"], asked["payload"], ctx).output.model_dump(mode="json")
    except (OpDenied, ValueError, FileNotFoundError) as exc:
        say(problem=str(exc))
    except Exception as exc:
        say(problem=f"It stopped on an error of the lab ({type(exc).__name__}: {exc}).")
        raise
    else:
        say(output=out)


if __name__ == "__main__":  # its own workers import this module again
    main()
