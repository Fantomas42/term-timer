"""Fingerprint of the code a program runs from."""
from functools import cache
from hashlib import blake2s
from pathlib import Path
from typing import Final

import cubing_algs

import term_timer

EXCLUDED: Final = frozenset({'tests', 'poc'})


@cache
def fingerprint() -> str:
    """
    Tell one version of the code from another.

    The files are read, not their version: during the development, the
    code changes and its version does not. Called first when a program
    starts, since the files may change under a running one.

    Returns:
        A short digest of term-timer and of cubing_algs.

    """
    digest = blake2s(digest_size=5)

    for package in (term_timer, cubing_algs):
        root = Path(str(package.__file__)).parent

        for path in sorted(root.rglob('*.py')):
            relative = path.relative_to(root)
            if EXCLUDED.isdisjoint(relative.parts):
                digest.update(str(relative).encode())
                digest.update(path.read_bytes())

    return digest.hexdigest()
