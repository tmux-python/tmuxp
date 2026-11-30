from __future__ import annotations

import logging
import sys
from typing import TypeVar

logger = logging.getLogger(__name__)

PY3 = sys.version_info[0] >= 3
PYMINOR = sys.version_info[1]
PYPATCH = sys.version_info[2]


_T = TypeVar("_T")


def _identity(x: _T) -> _T:
    """Return *x* unchanged — used as a no-op decorator.

    Examples
    --------
    >>> from tmuxp._compat import _identity

    Strings pass through unchanged:

    >>> _identity("hello")
    'hello'

    Integers pass through unchanged:

    >>> _identity(42)
    42
    """
    return x


breakpoint = breakpoint  # noqa: A001


implements_to_string = _identity
