"""Public console entry point."""

import sys
from . import core, ebpf, watch


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ["ebpf-sample", "watch"]:
        try:
            return (ebpf.main if argv[0] == "ebpf-sample" else watch.main)(argv[1:])
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("DrivesKeeper: UNKNOWN: " + str(error), file=sys.stderr)
            return 3
    return core.cli(argv)
