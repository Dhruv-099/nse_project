"""Parsers: raw NSE file bytes -> typed rows. Pure functions, no I/O."""


class ParseError(ValueError):
    """The file does not match any known format, or a row cannot be read."""
