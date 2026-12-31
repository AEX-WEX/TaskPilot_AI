"""Optional Gmail OAuth integration.

The app never sends email implicitly: a draft must exist and the user must call the send endpoint
with ``confirm=true`` (see ``api/routes/jobs.py``). Tokens are stored encrypted (Fernet). If Google
OAuth credentials are not configured, the integration reports ``configured=false`` and the app stays
fully usable: drafts can be copied into any mail client.
"""
from __future__ import annotations

import base64
import email.message
import html
import re
import mimetypes
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import BadRequestError, NotFoundError, ProviderUnavailableError
from app.core.logging import get_logger
from app.core.timeutil import ensure_utc, utcnow
from app.models.job import EmailDraft, GmailCredential, JobApplication, JobApplicationEvent
from app.services import attachments
from app.models.task import Attachment, Task
from app.models.user import User

log = get_logger("integrations.gmail")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
# Smallest useful access: send mail and see the account's address. The app cannot read the mailbox.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.send", "openid", "email"]


def _client_credentials() -> tuple[str, str]:
    return (settings.google_client_id or "").strip(), (settings.google_client_secret or "").strip()


def is_configured() -> bool:
    cid, secret = _client_credentials()
    return bool(cid and secret)


def _token_key() -> str | None:
    """Separate key for Gmail tokens, or None to use the general encryption key."""
    return (settings.gmail_token_encryption_key or "").strip() or None


async def get_credential(db: AsyncSession, user_id: uuid.UUID) -> GmailCredential | None:
    return await db.get(GmailCredential, user_id)


async def gmail_status(db: AsyncSession, user: User) -> dict:
    """What the settings screen shows. It reads our database only and does not check with Google."""
    cred = await get_credential(db, user.id)
    configured = is_configured()
    return {
        "configured": configured,
        "connected": cred is not None and bool(cred.refresh_token_encrypted or cred.access_token_encrypted),
        "email": cred.email if cred else None,
        "can_connect": configured,
    }


def create_state_token(user_id: uuid.UUID) -> str:
    """Signed value that Google sends back to the callback, telling it which user started the sign-in.

    The callback has no login check of its own, so this token identifies the user. Valid for 15 minutes.
    """
    payload = {
        "sub": str(user_id),
        "purpose": "gmail_oauth_state",
        "nonce": secrets.token_urlsafe(12),
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=15)).timestamp()),
    }
    return jwt.encode(payload, settings.app_secret_key, algorithm="HS256")


def verify_state_token(state: str) -> uuid.UUID:
    """Return the user id from the state token, or raise BadRequestError if it is expired or invalid."""
    try:
        payload = jwt.decode(state, settings.app_secret_key, algorithms=["HS256"])
        # Login tokens are signed with the same secret. This check stops one from being used here.
        if payload.get("purpose") != "gmail_oauth_state":
            raise ValueError("wrong purpose")
        return uuid.UUID(payload["sub"])
    except Exception as exc:  # noqa: BLE001
        raise BadRequestError("The Google sign-in session expired or is invalid. Please try connecting again.", code="invalid_oauth_state") from exc


def build_auth_url(user: User) -> str:
    """Google consent page the browser is sent to."""
    cid, _ = _client_credentials()
    if not cid:
        raise BadRequestError("Google OAuth is not configured on the server.", code="gmail_not_configured")
    params = {
        "client_id": cid,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": " ".join(GMAIL_SCOPES),
        # offline + consent make Google return a refresh token every time, so sending works after the first hour.
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": create_state_token(user.id),
        "login_hint": user.email,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


async def exchange_code_for_tokens(code: str) -> dict:
    """Swap the one-time code from the callback for access and refresh tokens."""
    cid, secret = _client_credentials()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": cid,
                "client_secret": secret,
                "redirect_uri": settings.google_oauth_redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
    if resp.status_code != 200:
        # Show Google's own reason when there is one.
        detail = ""
        try:
            detail = resp.json().get("error_description") or resp.json().get("error") or ""
        except Exception:  # noqa: BLE001
            detail = resp.text[:200]
        raise BadRequestError(f"Google rejected the authorization code: {detail or resp.status_code}", code="gmail_exchange_failed")
    return resp.json()


async def fetch_gmail_profile(access_token: str) -> str | None:
    """Email address of the connected account, or None. A failure here does not stop the connection."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
            if resp.status_code == 200:
                return resp.json().get("email")
    except Exception as exc:  # noqa: BLE001
        log.warning("gmail_profile_fetch_failed", error=str(exc)[:200])
    return None


async def handle_oauth_callback(db: AsyncSession, code: str, state: str) -> tuple[User, GmailCredential]:
    """Finish the sign-in: check the state, get the tokens and save them encrypted (commits)."""
    if not is_configured():
        raise BadRequestError("Google OAuth is not configured on the server.", code="gmail_not_configured")
    user_id = verify_state_token(state)
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found.")
    tokens = await exchange_code_for_tokens(code)
    access_token = tokens.get("access_token")
    if not access_token:
        raise BadRequestError("Google did not return an access token.", code="gmail_exchange_failed")
    refresh_token = tokens.get("refresh_token")
    expires_in = int(tokens.get("expires_in") or 3600)
    email_address = await fetch_gmail_profile(access_token)
    cred = await db.get(GmailCredential, user.id)
    key = _token_key()
    if cred is None:
        cred = GmailCredential(user_id=user.id)
        db.add(cred)
    cred.email = email_address or (user.email if not cred.email else cred.email)
    cred.access_token_encrypted = encrypt_secret(access_token, key)
    # Keep the old refresh token when Google does not send a new one.
    if refresh_token:
        cred.refresh_token_encrypted = encrypt_secret(refresh_token, key)
    # Treat the token as expired one minute early, so it cannot run out during a request.
    cred.token_expires_at = utcnow() + timedelta(seconds=expires_in - 60)
    cred.scope = tokens.get("scope") or " ".join(GMAIL_SCOPES)
    cred.updated_at = utcnow()
    await db.commit()
    await db.refresh(cred)
    return user, cred


async def disconnect_gmail(db: AsyncSession, user: User) -> None:
    """Delete the saved tokens (commits). The permission itself stays in the user's Google account."""
    cred = await get_credential(db, user.id)
    if cred is not None:
        await db.delete(cred)
        await db.commit()


async def _valid_access_token(db: AsyncSession, user: User, cred: GmailCredential) -> str:
    """Return a working access token, refreshing and saving it when needed (commits).

    Raises BadRequestError when the user has to connect Gmail again.
    """
    key = _token_key()
    access = decrypt_secret(cred.access_token_encrypted, key)
    expires = ensure_utc(cred.token_expires_at)
    if access and (expires is None or expires > utcnow() + timedelta(seconds=30)):
        return access
    refresh = decrypt_secret(cred.refresh_token_encrypted, key)
    if not refresh:
        raise BadRequestError("Gmail access expired and no refresh token is stored. Please reconnect Gmail.", code="gmail_reconnect_required")
    cid, secret = _client_credentials()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={"client_id": cid, "client_secret": secret, "refresh_token": refresh, "grant_type": "refresh_token"},
            headers={"Accept": "application/json"},
        )
    if resp.status_code != 200:
        raise BadRequestError("Could not refresh the Gmail token. Please reconnect Gmail.", code="gmail_refresh_failed")
    data = resp.json()
    access = data.get("access_token")
    if not access:
        raise BadRequestError("Google did not return an access token.", code="gmail_refresh_failed")
    cred.access_token_encrypted = encrypt_secret(access, key)
    cred.token_expires_at = utcnow() + timedelta(seconds=int(data.get("expires_in") or 3600) - 60)
    await db.commit()
    return access


def _encode_message(sender: str, to: str, subject: str, body: str, files: list[Attachment] | None = None) -> str:
    """Build the email and encode it the way the Gmail API expects (base64url)."""
    msg = email.message.EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    # Drafts may contain **bold**. The plain text version drops the stars; an HTML version is added only
    # when there is bold text. The body is escaped first, so it cannot inject HTML.
    bold = re.compile(r"\*\*([^*\n]+)\*\*")
    msg.set_content(bold.sub(r"\1", body))
    if bold.search(body):
        formatted = bold.sub(r"<strong>\1</strong>", html.escape(body))
        msg.add_alternative("<div>" + formatted.replace("\n", "<br>") + "</div>", subtype="html")
    for file in files or []:
        mime = mimetypes.guess_type(file.filename)[0] or "application/octet-stream"
        major, minor = mime.split("/", 1)
        msg.add_attachment(attachments.resolve_file(file).read_bytes(), maintype=major, subtype=minor, filename=file.filename)
    raw = msg.as_bytes()
    return base64.urlsafe_b64encode(raw).decode("ascii")


async def send_draft_via_gmail(db: AsyncSession, user: User, draft: EmailDraft, *, mark_task_done: bool = True, attachment_ids: list[uuid.UUID] | None = None) -> EmailDraft:
    """Send an existing draft through Gmail. Caller MUST have verified explicit user confirmation.

    On success it marks the draft as sent, adds an event to the job application and, unless
    ``mark_task_done`` is False, completes the linked task. Commits, also when saving an error.
    """
    # Check everything before calling Google. A draft already marked as sent is refused.
    if draft.status == "sent":
        raise BadRequestError("This draft was already sent.", code="draft_already_sent")
    if not draft.to_email:
        raise BadRequestError("Add a recipient email before sending.", code="missing_recipient")
    if not draft.subject.strip() or not draft.body.strip():
        raise BadRequestError("The draft needs a subject and a body before sending.", code="empty_draft")
    if not is_configured():
        raise BadRequestError(
            "Gmail is not configured on the server. Copy the draft into your email client instead.",
            code="gmail_not_configured",
        )
    cred = await get_credential(db, user.id)
    if cred is None:
        raise BadRequestError("Connect your Gmail account first.", code="gmail_not_connected")
    access = await _valid_access_token(db, user, cred)
    sender = cred.email or user.email
    files = []
    # Files must belong to the user and to the same job application as the draft.
    for file_id in dict.fromkeys(attachment_ids or []):
        file = await attachments.get_attachment_or_404(db, user, file_id)
        if not draft.job_application_id or file.job_application_id != draft.job_application_id:
            raise BadRequestError("Choose files from this application.")
        files.append(file)
    # Gmail's attachment limit.
    if sum(file.size_bytes for file in files) > 25_000_000:
        raise BadRequestError("Selected attachments exceed 25 MB.")
    payload = {"raw": _encode_message(sender, str(draft.to_email), draft.subject, draft.body, files)}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                GMAIL_SEND_URL, json=payload, headers={"Authorization": f"Bearer {access}"}
            )
    # Save the reason on the draft so the user can see it later.
    except httpx.HTTPError as exc:
        draft.error = f"Network error while contacting Gmail: {str(exc)[:200]}"
        await db.commit()
        raise ProviderUnavailableError("Could not reach Gmail. Check your connection and try again.") from exc
    if resp.status_code not in (200, 201):
        detail = ""
        try:
            detail = resp.json().get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            detail = resp.text[:200]
        # Permission problem: reconnecting helps. Other errors are reported as temporary.
        if resp.status_code in (401, 403):
            draft.error = f"Gmail rejected the request ({resp.status_code}): {detail[:200]}"
            await db.commit()
            raise BadRequestError("Gmail rejected the request. Reconnect Gmail and try again.", code="gmail_send_rejected")
        draft.error = f"Gmail error {resp.status_code}: {detail[:200]}"
        await db.commit()
        raise ProviderUnavailableError(f"Gmail could not send the email right now ({resp.status_code}).")
    # The email is out. Record it on the draft, the job application and the linked task.
    data = resp.json()
    draft.status = "sent"
    draft.sent_at = utcnow()
    draft.message_id = data.get("id")
    draft.error = None
    draft.provider = "gmail"
    if draft.job_application_id:
        job = await db.get(JobApplication, draft.job_application_id)
        # Ownership checks again, because db.get does not filter by user.
        if job is not None and job.user_id == user.id:
            db.add(
                JobApplicationEvent(
                    application_id=job.id, user_id=user.id, type="email_sent",
                    note=f"Email sent to {draft.to_email}: {draft.subject}"[:500],
                    meta={"draft_id": str(draft.id), "message_id": draft.message_id},
                )
            )
            if job.stage == "applied" and (draft.purpose == "follow_up"):
                job.stage = "follow_up_required"
    if draft.task_id and mark_task_done:
        task = await db.get(Task, draft.task_id)
        if task is not None and task.user_id == user.id:
            from app.services import tasks as task_service

            if task.status == "active":
                await task_service.complete_task(db, user, task)
    await db.commit()
    await db.refresh(draft)
    return draft
