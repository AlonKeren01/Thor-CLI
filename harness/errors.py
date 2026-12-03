class ThorError(Exception):
    """An expected error that can be shown without a traceback."""


class PatchDeclined(ThorError):
    """The user declined a proposed edit."""
