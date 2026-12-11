"""Minimal adapter contract for polygon datasets.

Adapters are responsible for source parsing and lossless mapping into the
DualTopoFill JSONL case schema. They must not modify source files or repair
geometries silently.
"""
from abc import ABC, abstractmethod


class DatasetAdapter(ABC):
    name = "abstract"

    @abstractmethod
    def audit(self):
        """Return a JSON-serializable source-schema audit."""
        raise NotImplementedError

    @abstractmethod
    def iter_cases(self):
        """Yield canonical DualTopoFill cases with source provenance."""
        raise NotImplementedError
