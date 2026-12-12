class ClientError(Exception):
    """An expected error that can be shown without a traceback."""


class ScriptError(ClientError):
    """A failure that exits the client even when sourced interactively."""

    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status
