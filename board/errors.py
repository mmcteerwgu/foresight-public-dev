"""Problems whose messages are safe to show the owner."""


class NotFound(Exception):
    """The bucket, column, task or notice does not exist."""


class Invalid(Exception):
    """The request breaks a rule."""
