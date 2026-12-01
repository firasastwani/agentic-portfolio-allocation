class ThesisSystemError(Exception):
    """Base class for all errors raised by this system."""


class ConfigError(ThesisSystemError):
    """Configuration is missing or invalid."""


class RiskLimitError(ThesisSystemError):
    """A proposed trade breaks a hard risk limit."""


class StaleDataError(ThesisSystemError):
    """Market data failed validation and must not be used."""


class ExecutionDisabledError(ThesisSystemError):
    """An order was requested while execution is off or the kill switch is engaged."""
