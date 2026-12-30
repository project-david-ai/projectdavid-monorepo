import logging


class LoggingUtility(logging.LoggerAdapter):
    """The standard logger, by the name under which SDK releases up to 1.134 import it.

    New code takes ``logging.getLogger(__name__)``. This one adds no handler and no level, so
    the program that uses such a release decides where its lines go (INV-SDK-05).
    """

    def __init__(self, app=None, include_caller_info=True):
        super().__init__(logging.getLogger(__name__), {})
