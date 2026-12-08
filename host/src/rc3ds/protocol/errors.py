class ProtocolError(Exception):
    """The peer sent bytes that do not follow the protocol."""


class BadMagicError(ProtocolError):
    pass


class UnsupportedVersionError(ProtocolError):
    pass


class BadFlagsError(ProtocolError):
    pass


class PayloadTooLargeError(ProtocolError):
    pass


class MalformedPayloadError(ProtocolError):
    pass
