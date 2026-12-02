"""A member's notifications (the in-app inbox) and delivery channels."""

import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import notify, webpush
from ..deps import get_current_user, get_db
from ..models import Notification, NotificationChannel, User
from ..schemas import (
    ChannelIn,
    ChannelOut,
    ChannelPatch,
    ChannelsOverview,
    JobOut,
    NotificationKind,
    NotificationList,
    NotificationsRead,
    UnreadCount,
)
from ..server_settings import get_str
from ..sessions import client_label

router = APIRouter(prefix="/api/me", tags=["notifications"])


def _unread(db: Session, user: User) -> int:
    return db.scalar(
        select(func.count(Notification.id)).where(
            Notification.user_id == user.id, Notification.read_at.is_(None)
        )
    ) or 0


@router.get("/notifications", response_model=NotificationList)
def list_notifications(
    unread_only: bool = False,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = select(Notification).where(Notification.user_id == user.id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    items = db.scalars(
        query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)
    ).all()
    return NotificationList(unread=_unread(db, user), items=items)


@router.get("/notifications/unread", response_model=UnreadCount)
def unread_count(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return UnreadCount(unread=_unread(db, user))


@router.post("/notifications/read", response_model=UnreadCount)
def mark_read(
    req: NotificationsRead,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = update(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    )
    if not req.all:
        if not req.ids:
            return UnreadCount(unread=_unread(db, user))
        query = query.where(Notification.id.in_(req.ids))
    db.execute(query.values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return UnreadCount(unread=_unread(db, user))


@router.delete("/notifications/{notification_id}", status_code=204)
def delete_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.get(Notification, notification_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    db.delete(row)
    db.commit()


def _channel_out(channel: NotificationChannel) -> ChannelOut:
    browser = channel.kind == "browser"
    return ChannelOut(
        id=channel.id,
        kind=channel.kind,
        # A push endpoint is a capability URL: never echoed back.
        target="" if browser else channel.target,
        label=notify.browser_keys(channel).get("label", "") if browser else "",
        has_secret=bool(channel.secret) and not browser,
        cadence=channel.cadence,
        enabled=channel.enabled,
        created_at=channel.created_at,
        last_sent_at=channel.last_sent_at,
        last_error=channel.last_error,
    )


def _check_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a full http:// or https:// address"
        )
    return url


def _get_channel(db: Session, user: User, channel_id: int) -> NotificationChannel:
    channel = db.get(NotificationChannel, channel_id)
    if channel is None or channel.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Channel not found")
    return channel


def _check_allowed(db: Session, user: User, kind: str) -> None:
    if kind == "email" and not notify.email_configured(db):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Email needs a mail server: an admin sets one up in Settings › Notification delivery",
        )
    if kind == "browser" and not notify.browser_allowed(db):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Browser notifications are turned off on this server"
        )
    if kind in ("ntfy", "webhook") and not notify.push_allowed(db, user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "An admin has not allowed ntfy and webhook channels for your account",
        )


@router.get("/notification-channels", response_model=ChannelsOverview)
def list_channels(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    channels = db.scalars(
        select(NotificationChannel)
        .where(NotificationChannel.user_id == user.id)
        .order_by(NotificationChannel.id)
    ).all()
    return ChannelsOverview(
        channels=[_channel_out(c) for c in channels],
        kinds=[NotificationKind(id=k, label=v) for k, v in notify.KINDS.items()],
        email_available=notify.email_configured(db),
        email_address=user.email,
        push_allowed=notify.push_allowed(db, user),
        links_included=bool(get_str(db, "public_url").strip()),
        browser_allowed=notify.browser_allowed(db),
        browser_key=webpush.public_key(db) if notify.browser_allowed(db) else "",
    )


@router.post("/notification-channels", response_model=ChannelOut, status_code=201)
def add_channel(
    req: ChannelIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Email always goes to the account's own address; ntfy and webhook
    channels take a URL (and ntfy an optional access token); browser
    channels take a PushSubscription (endpoint as ``target``, plus its
    ``p256dh`` and ``auth`` keys)."""
    _check_allowed(db, user, req.kind)
    if req.kind == "browser":
        return _add_browser(db, user, req, request)
    target = "" if req.kind == "email" else _check_url(req.target)
    if req.kind == "email" and db.scalar(
        select(NotificationChannel.id).where(
            NotificationChannel.user_id == user.id, NotificationChannel.kind == "email"
        )
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have an email channel")
    channel = NotificationChannel(
        user_id=user.id,
        kind=req.kind,
        target=target,
        secret=req.secret.strip() if req.kind == "ntfy" else "",
        cadence=req.cadence,
        created_at=datetime.now(timezone.utc),
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return _channel_out(channel)


def _add_browser(db: Session, user: User, req: ChannelIn, request: Request) -> ChannelOut:
    endpoint = req.target.strip()
    if not webpush.endpoint_allowed(endpoint):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "That is not a browser push service address"
        )
    try:
        p256dh, auth = webpush.b64url_decode(req.p256dh), webpush.b64url_decode(req.auth)
        if len(p256dh) != 65 or len(auth) != 16:
            raise ValueError
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "The subscription keys are not valid"
        ) from None
    secret = json.dumps({
        "p256dh": req.p256dh, "auth": req.auth,
        "label": client_label(request.headers.get("user-agent", "")),
    })
    # The same browser subscribing again updates its channel.
    channel = db.scalar(
        select(NotificationChannel).where(
            NotificationChannel.kind == "browser", NotificationChannel.target == endpoint
        )
    )
    if channel is not None and channel.user_id != user.id:
        db.delete(channel)
        db.flush()
        channel = None
    if channel is None:
        channel = NotificationChannel(
            user_id=user.id, kind="browser", target=endpoint,
            created_at=datetime.now(timezone.utc),
        )
        db.add(channel)
    channel.secret = secret
    channel.cadence = req.cadence
    channel.enabled = True
    channel.last_error = ""
    db.commit()
    db.refresh(channel)
    return _channel_out(channel)


@router.patch("/notification-channels/{channel_id}", response_model=ChannelOut)
def update_channel(
    channel_id: int,
    req: ChannelPatch,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    channel = _get_channel(db, user, channel_id)
    if req.target is not None and channel.kind not in ("email", "browser"):
        channel.target = _check_url(req.target)
    if req.secret is not None and channel.kind == "ntfy":
        channel.secret = req.secret.strip()
    if req.cadence is not None:
        channel.cadence = req.cadence
    if req.enabled is not None:
        if req.enabled and not channel.enabled:
            _check_allowed(db, user, channel.kind)
            # Re-enabling starts fresh rather than replaying everything missed.
            channel.last_sent_at = datetime.now(timezone.utc)
        channel.enabled = req.enabled
    db.commit()
    db.refresh(channel)
    return _channel_out(channel)


@router.delete("/notification-channels/{channel_id}", status_code=204)
def delete_channel(
    channel_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    db.delete(_get_channel(db, user, channel_id))
    db.commit()


@router.post(
    "/notification-channels/{channel_id}/test", response_model=JobOut, status_code=202
)
def test_channel(
    channel_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Send a test message now, whatever the cadence. A background job;
    its report says ``{"ok": bool, "error": str}``."""
    channel = _get_channel(db, user, channel_id)
    _check_allowed(db, user, channel.kind)
    channel_id = channel.id

    def work(job_db: Session) -> dict:
        target = job_db.get(NotificationChannel, channel_id)
        if target is None:
            return {"ok": False, "error": "Channel not found"}
        sample = Notification(
            user_id=target.user_id,
            kind="inbox",
            title="Test notification",
            body="If you can read this, ResearchShelf can reach this channel.",
            link="/settings/notifications",
            created_at=datetime.now(timezone.utc),
        )
        try:
            notify.send_to_channel(job_db, target, [sample])
        except Exception as exc:
            target.last_error = str(exc)[:500] or exc.__class__.__name__
            job_db.commit()
            return {"ok": False, "error": target.last_error}
        target.last_error = ""
        job_db.commit()
        return {"ok": True, "error": ""}

    return request.app.state.jobs.start("notification-test", 0, work, user_id=user.id)
