class PlatformError(Exception):
    """An expected refusal. The message is safe to show to the person asking."""
    status = "error"


class Declined(PlatformError):
    """The question or request falls outside what is defined."""
    status = "declined"


class Denied(PlatformError):
    """The person asking may not have this."""
    status = "denied"


class Unverifiable(PlatformError):
    """The access rules could not be shown to hold for this query, so it does not run. This is a bug to fix."""


class BuildFailed(Exception):
    """The new data was not published. The previous release keeps serving."""
