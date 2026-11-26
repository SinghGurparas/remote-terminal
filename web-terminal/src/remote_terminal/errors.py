class RemoteTerminalError(Exception):
    code = "internal_error"
    http_status = 500

    def __init__(self, message: str = ""):
        super().__init__(message or self.code)
        self.message = message or self.code


class ConfigError(RemoteTerminalError):
    code = "config_invalid"


class NonLoopbackBindError(ConfigError):
    code = "non_loopback_bind"


class AuthError(RemoteTerminalError):
    code = "invalid_credentials"
    http_status = 401


class PreauthRequiredError(RemoteTerminalError):
    code = "preauth_required"
    http_status = 401


class UnauthenticatedError(RemoteTerminalError):
    code = "unauthenticated"
    http_status = 401


class InvalidTokenError(RemoteTerminalError):
    code = "invalid_token"
    http_status = 401


class RateLimitedError(RemoteTerminalError):
    code = "rate_limited"
    http_status = 429

    def __init__(self, retry_after_s: float, message: str = ""):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class SessionActiveError(RemoteTerminalError):
    code = "session_active"
    http_status = 409


class OriginForbiddenError(RemoteTerminalError):
    code = "origin_forbidden"
    http_status = 403


class InsecureTransportError(RemoteTerminalError):
    code = "insecure_transport"
    http_status = 400


class MalformedRequestError(RemoteTerminalError):
    code = "malformed_request"
    http_status = 400


class PayloadTooLargeError(RemoteTerminalError):
    code = "payload_too_large"
    http_status = 413


class UnsupportedMediaTypeError(RemoteTerminalError):
    code = "unsupported_media_type"
    http_status = 415


class PamError(RemoteTerminalError):
    code = "pam_error"


class PamUnavailableError(PamError):
    code = "pam_unavailable"


class InhibitError(RemoteTerminalError):
    code = "inhibit_failed"


class TunnelUnavailableError(RemoteTerminalError):
    code = "tunnel_unavailable"


class TunnelStartError(RemoteTerminalError):
    code = "tunnel_start_failed"


class PtySpawnError(RemoteTerminalError):
    code = "pty_spawn_failed"
