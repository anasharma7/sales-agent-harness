"""Command-line entry point. Kept thin: real work lives in library modules."""

import sys

from harness import __version__


def main(argv: list[str] | None = None) -> int:
    print(f"harness {__version__}: skeleton (no commands yet)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
