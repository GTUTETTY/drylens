"""DryLens: multi-language Tree-sitter CLI and MCP server for high-leverage DRY refactors."""

from drylens.models import (
    CloneFinding,
    ConstantFinding,
    Occurrence,
    RefactorRecommendation,
    ScanOptions,
    ScanReport,
)
from drylens.scanner import scan_directory

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "CloneFinding",
    "ConstantFinding",
    "Occurrence",
    "RefactorRecommendation",
    "ScanOptions",
    "ScanReport",
    "scan_directory",
]
