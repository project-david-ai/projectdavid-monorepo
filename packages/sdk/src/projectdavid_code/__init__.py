"""The start of ``projectdavid-code`` (spec 016, contracts/clients-and-self-hosting.md, section 5).

The command takes its settings from the environment that it was started with and from its options,
never from a file of the checkout that it works on (INV-SDK-01). The SDK reads the nearest ``.env``
file above its own folder as soon as it is imported, for the programs that use it as a library, and
importing any module of a package imports the package first. So the command starts here, beside the
SDK's package, and turns that reading off before it imports the SDK.
"""

from __future__ import annotations

import sys

import dotenv


def _read_nothing(*_args: object, **_settings: object) -> bool:
    """In place of ``load_dotenv``, which answers whether it set anything."""
    return False


def main() -> None:
    """The ``projectdavid-code`` console script."""
    dotenv.load_dotenv = _read_nothing
    from projectdavid.cli.code import run

    sys.exit(run())
