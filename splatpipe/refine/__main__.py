"""Run plain-wall refinement on a job."""

import sys

from splatpipe.step import step_main


def main(argv: list[str] | None = None) -> int:
    return step_main("refine", "splatpipe.refine", argv)


if __name__ == "__main__":
    sys.exit(main())
