"""Plain-English error mapping for Google and Graph API failures."""
from __future__ import annotations

import json


class PlatformError(Exception):
    """An error that is safe and useful to show to the user."""

    def __init__(self, message: str, hint: str = "", reconnect: bool = False,
                 code: int | str | None = None, subcode: int | str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.reconnect = reconnect
        self.code = code
        self.subcode = subcode

    @property
    def auth_like(self) -> bool:
        """Errors where a different token might still work (Instagram fallback)."""
        try:
            c = int(self.code)
        except (TypeError, ValueError):
            return self.reconnect
        return self.reconnect or c in (10, 190) or 200 <= c <= 299

    def to_dict(self) -> dict:
        return {"message": self.message, "hint": self.hint, "reconnect": self.reconnect}


# ---------------------------------------------------------------- Google ---

def from_google(exc) -> PlatformError:
    """Map a googleapiclient HttpError."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    reason, message = "", ""
    try:
        payload = json.loads(exc.content.decode("utf-8"))
        err = payload.get("error", {})
        message = err.get("message", "")
        details = err.get("errors") or []
        if details:
            reason = details[0].get("reason", "")
    except Exception:
        message = str(exc)

    if reason == "quotaExceeded" or "quotaExceeded" in message:
        return PlatformError(
            "YouTube says your Google project has used up its daily quota.",
            "The quota resets at midnight Pacific time. Try again after that, or request more quota in the Google Cloud console.",
            code=reason,
        )
    if reason == "uploadLimitExceeded":
        return PlatformError(
            "YouTube says this channel has reached its daily upload limit.",
            "Wait 24 hours and retry. Verifying the channel with a phone number raises the limit.",
            code=reason,
        )
    if reason in ("youtubeSignupRequired", "channelNotFound"):
        return PlatformError(
            "This Google account does not have a YouTube channel yet.",
            "Create the channel at youtube.com first, then reconnect.",
            code=reason,
        )
    if status == 401 or reason in ("authError", "invalid_grant"):
        return PlatformError(
            "YouTube no longer accepts your sign-in.",
            "Reconnect YouTube on the Accounts screen. If it keeps happening every 7 days, your Google app is in Testing mode.",
            reconnect=True,
            code=reason or 401,
        )
    if reason in ("forbidden", "insufficientPermissions", "accessNotConfigured") or status == 403:
        return PlatformError(
            message or "YouTube refused the request.",
            "Check that YouTube Data API v3 is enabled in your Google Cloud project, then reconnect YouTube to grant upload permission.",
            reconnect=reason == "insufficientPermissions",
            code=reason or 403,
        )
    if reason in ("invalidTitle", "invalidDescription", "invalidTags", "invalidCategoryId"):
        return PlatformError(f"YouTube rejected a field: {message}", "Fix the YouTube tab and retry.", code=reason)
    return PlatformError(message or "YouTube returned an error.", "Retry in a minute.", code=reason or status)


# ----------------------------------------------------------------- Graph ---

RATE_CODES = {4, 9, 17, 32, 341, 613}
AUTH_SUBCODES = {458, 459, 460, 463, 464, 467}


def from_graph(payload: dict | None, status: int | None = None) -> PlatformError:
    """Map a Graph API error body ({"error": {...}})."""
    err = (payload or {}).get("error") or {}
    if not err and payload and "debug_info" in payload:  # rupload.facebook.com errors
        info = payload["debug_info"]
        return PlatformError(
            f"Meta's upload server said: {info.get('message', 'upload failed')}",
            "Check the video against the limits for this platform, or use Make it fit everywhere.",
        )
    message = err.get("error_user_msg") or err.get("message") or "Meta returned an error."
    title = err.get("error_user_title")
    if title and err.get("error_user_msg"):
        message = f"{title}: {message}"
    code = err.get("code")
    sub = err.get("error_subcode")
    low = message.lower()

    try:
        icode = int(code)
    except (TypeError, ValueError):
        icode = None
    try:
        isub = int(sub)
    except (TypeError, ValueError):
        isub = None

    if "page publishing authorization" in low or isub == 1366046:
        return PlatformError(
            message,
            "This Page must finish Page Publishing Authorization before apps can post. Do it in Meta Business Suite, then retry.",
            code=code, subcode=sub,
        )
    if icode == 190 or isub in AUTH_SUBCODES:
        return PlatformError(
            message,
            "Your Facebook login expired or was revoked. Reconnect Facebook and Instagram on the Accounts screen.",
            reconnect=True, code=code, subcode=sub,
        )
    if icode in RATE_CODES or "rate limit" in low or "too many" in low or "reached the limit" in low:
        return PlatformError(
            message,
            "You hit a posting limit (Instagram: 100 API posts per 24 h, Facebook Reels: 30 per 24 h). Wait and retry later.",
            code=code, subcode=sub,
        )
    if icode == 10 or (icode is not None and 200 <= icode <= 299):
        return PlatformError(
            message,
            "A permission is missing. Reconnect and accept every permission. In Development mode your Facebook user must have a role on the app.",
            code=code, subcode=sub,
        )
    if icode == 368:
        return PlatformError(
            message,
            "Facebook has temporarily blocked posting from this account. Wait a day and try again.",
            code=code, subcode=sub,
        )
    if icode in (1, 2) or (status and status >= 500):
        return PlatformError(message, "Meta had a temporary problem. Retry in a minute.", code=code, subcode=sub)
    return PlatformError(message, "", code=code, subcode=sub)
