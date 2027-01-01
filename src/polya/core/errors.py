"""Errors shared by transports, workspace operations and entry points."""


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def must(test, message, status=400):
    if not test:
        raise Problem(status, message)


class Cancelled(Exception):
    pass
