"""Turns the names that a C++ compiler gives to functions and variables back into those of
the source, without parameters nor template arguments: std::vector::push_back."""

from __future__ import annotations

import re
from functools import lru_cache

_ANONYMOUS = "_GLOBAL__N_1"
_STANDARD = {
    "St": "std",
    "Sa": "std::allocator",
    "Sb": "std::basic_string",
    "Ss": "std::string",
    "Si": "std::istream",
    "So": "std::ostream",
    "Sd": "std::iostream",
}
_OPERATORS = {
    **{"nw": " new", "na": " new[]", "dl": " delete", "da": " delete[]", "co": "~", "pl": "+"},
    **{"ps": "+", "mi": "-", "ng": "-", "ml": "*", "de": "*", "dv": "/", "rm": "%", "an": "&"},
    **{"ad": "&", "or": "|", "eo": "^", "aS": "=", "pL": "+=", "mI": "-=", "mL": "*=", "dV": "/="},
    **{"rM": "%=", "aN": "&=", "oR": "|=", "eO": "^=", "ls": "<<", "rs": ">>", "lS": "<<="},
    **{"rS": ">>=", "eq": "==", "ne": "!=", "lt": "<", "gt": ">", "le": "<=", "ge": ">="},
    **{"ss": "<=>", "nt": "!", "aa": "&&", "oo": "||", "pp": "++", "mm": "--", "cm": ","},
    **{"pm": "->*", "pt": "->", "cl": "()", "ix": "[]"},
}
_NUMBERED = re.compile(r"[ST][0-9A-Z]*_|A\d+_|fL?\d*p\w?\d*_")
"""What was named before, a template parameter, the size of an array or a parameter."""
_VALUE = re.compile(r"n?\w*?E")
_NUMBER = re.compile(r"\d+")


@lru_cache(maxsize=4096)
def readable(symbol: str) -> str:
    """The name in the source, or the symbol itself when it is no name of C++."""
    if not symbol.startswith("_Z"):
        return symbol
    try:
        return "::".join(_Name(symbol[2:]).whole())
    except (IndexError, ValueError, KeyError):
        return symbol


class _Name:
    """Reads the names at the start of a mangled one, as the C++ ABI of Itanium writes it."""

    def __init__(self, mangled: str) -> None:
        self._text = mangled
        self._at = 0

    def whole(self) -> list[str]:
        if self._takes("Z"):
            return [*self._local_scope(), *self._local()]
        if not self._takes("N"):
            return self._part([])
        while self._text[self._at] in "rVKRO":
            self._at += 1
        parts: list[str] = []
        while not self._takes("E"):
            parts = self._part(parts)
        return parts

    def _local_scope(self) -> list[str]:
        """The function that holds a name, which its parameters follow."""
        parts = self.whole()
        self._skip_to_the_end_of("a function")
        return parts

    def _local(self) -> list[str]:
        if self._takes("s"):
            return ["a text"]
        return self.whole()

    def _part(self, before: list[str]) -> list[str]:
        """Those before and the next one."""
        here = self._text[self._at]
        two = self._text[self._at : self._at + 2]
        if here == "I":
            self._skip_arguments()
            return before
        if here == "L":
            self._at += 1
            return self._part(before)
        if here.isdigit():
            return [*before, self._source_name()]
        if two in _STANDARD:
            self._at += 2
            known = [_STANDARD[two]]
            return self._part(known) if two == "St" and not before else known
        if here == "B":
            self._at += 1
            self._source_name()
            return before
        if here in "CD" and two[1].isdigit():
            self._at += 2
            return [*before, ("~" if here == "D" else "") + before[-1].rpartition("::")[2]]
        if two == "Ul":
            self._at += 2
            self._skip_to_the_end_of("a lambda")
            self._at = self._text.index("_", self._at) + 1
            return [*before, "a lambda"]
        self._at += 2
        if two == "cv":
            raise ValueError("an operator that converts to a type")
        return [*before, f"operator{_OPERATORS[two]}"]

    def _source_name(self) -> str:
        length = _NUMBER.match(self._text, self._at)
        if length is None:
            raise ValueError("no name")
        start = length.end()
        self._at = start + int(length[0])
        if self._at > len(self._text):
            raise ValueError("a name that ends early")
        name = self._text[start : self._at]
        return "(anonymous namespace)" if name == _ANONYMOUS else name

    def _takes(self, letter: str) -> bool:
        found = self._text[self._at] == letter
        self._at += found
        return found

    def _skip_arguments(self) -> None:
        self._at += 1
        self._skip_to_the_end_of("some template arguments")

    def _skip_to_the_end_of(self, what: str) -> None:
        """Goes past the E that ends what is open."""
        depth = 1
        while depth:
            if self._at >= len(self._text):
                raise ValueError(f"no end of {what}")
            letter = self._text[self._at]
            numbered = _NUMBERED.match(self._text, self._at)
            if letter.isdigit():
                self._source_name()
            elif numbered is not None:
                self._at = numbered.end()
            elif letter == "L":
                self._skip_a_value()
            else:
                depth += (letter in "NIXFJ") - (letter == "E")
                self._at += 1

    def _skip_a_value(self) -> None:
        """A number of some type, or something with a name."""
        self._at += 1
        if self._text.startswith("_Z", self._at):
            self._at += 2
            self._skip_to_the_end_of("a value")
            return
        if self._takes("N"):
            self._skip_to_the_end_of("a type")
        elif self._text[self._at].isdigit():
            self._source_name()
        else:
            self._at += 1
        value = _VALUE.match(self._text, self._at)
        if value is None:
            raise ValueError("no end of a value")
        self._at = value.end()
