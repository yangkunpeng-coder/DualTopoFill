#!/usr/bin/env python3
"""Public entry point for all DualTopoFill evaluations."""

from tools.evaluation import main
from tools.evaluation_build import library_path

__all__ = ['library_path', 'main']


if __name__ == '__main__':
    raise SystemExit(main())
