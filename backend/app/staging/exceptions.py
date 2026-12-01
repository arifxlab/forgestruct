"""Exceptions raised by durable staging implementations."""


class StagingError(Exception):
    """Base exception for durable staging failures."""


class InvalidStagingKeyError(StagingError):
    """Raised when a staging key is not a canonical UUID."""


class StagingObjectAlreadyExistsError(StagingError):
    """Raised when a staging key is already occupied."""


class StagingObjectNotFoundError(StagingError):
    """Raised when a required ready staging object does not exist."""


class StagingBackendError(StagingError):
    """Raised when a staging filesystem operation fails."""


class StagingUploadTooLargeError(StagingError):
    """Raised when an upload exceeds its configured size limit."""


class InvalidStagingChunkError(StagingError):
    """Raised when an upload stream produces an invalid chunk."""
