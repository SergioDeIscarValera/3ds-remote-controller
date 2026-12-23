"""Finds the programs of devkitARM."""

import os
import shutil
from pathlib import Path


class ToolchainError(Exception):
    """A program of devkitARM is not to be found."""


def find(program: str, variable: str) -> str:
    """The program that an environment variable names, else that of $DEVKITARM or of PATH."""
    chosen = os.environ.get(variable)
    if chosen:
        return chosen
    devkitarm = os.environ.get("DEVKITARM")
    if devkitarm and (Path(devkitarm) / "bin" / program).is_file():
        return str(Path(devkitarm) / "bin" / program)
    found = shutil.which(program)
    if found is None:
        raise ToolchainError(
            f"{program} not found: install devkitARM, set DEVKITARM, "
            f"or set {variable} to the program"
        )
    return found
