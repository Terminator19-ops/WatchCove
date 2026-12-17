"""Account-serialized rolling allowance; browser reports exclude pauses/buffering.

Reports are not proof of rendering. Already buffered bytes cannot be recalled.
"""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from backend.account_routes import account_transaction
from backend.auth_routes import AuthRoute
from backend.models import Media, Plan, PlaybackLease, ViewingInterval, User

router = APIRouter(prefix="/playback", route_class=AuthRoute)


class PlaybackService:
    def __init__(self, db, *, clock=None):
        self.db = db
        self.clock = clock or (lambda: datetime.now(UTC))

    def _settle(self, user):
        lease = self.db.get(PlaybackLease, user.id)
        now = self.clock()
        if lease is not None:
            end = min(now, lease.expires_at)
            if lease.playing and end > lease.last_report_at:
                remaining = self._usage(user)["remaining_seconds"]
                end = min(end, lease.last_report_at + timedelta(seconds=remaining))
                if end > lease.last_report_at:
                    self.db.add(ViewingInterval(user_id=user.id, started_at=lease.last_report_at, ended_at=end))
            lease.last_report_at = now
            self.db.flush()
        return lease

    def _usage(self, user):
        now = self.clock()
        cutoff = now - timedelta(days=7)
        rows = self.db.scalars(select(ViewingInterval).where(ViewingInterval.user_id == user.id,
                                                            ViewingInterval.ended_at > cutoff)).all()
        used = sum((min(now, r.ended_at) - max(cutoff, r.started_at)).total_seconds() for r in rows)
        allowance = user.viewing_seconds_override
        if allowance is None:
            allowance = self.db.get(Plan, user.plan_name).viewing_seconds
        return {"used_seconds": used, "allowance_seconds": allowance,
                "remaining_seconds": max(0, allowance - used)}

    def usage(self, user):
        self._settle(user)
        return self._usage(user)

    def start(self, user, media_id):
        media = self.db.get(Media, media_id)
        if media is None or media.owner_id != user.id:
            raise HTTPException(404, "Video not found")
        lease = self._settle(user)
        remaining = self._usage(user)["remaining_seconds"]
        if remaining <= 0:
            raise HTTPException(403, "Viewing allowance reached")
        now = self.clock()
        if lease is None:
            lease = PlaybackLease(user_id=user.id)
            self.db.add(lease)
        lease.id, lease.media_id = uuid4(), media.id
        lease.last_report_at, lease.playing = now, False
        lease.expires_at = now + timedelta(seconds=10)
        self.db.flush()
        return lease

    def heartbeat(self, user, lease_id, playing):
        lease = self.db.get(PlaybackLease, user.id)
        now = self.clock()
        if lease is None or lease.id != lease_id or lease.expires_at < now:
            raise HTTPException(409, "Playback ended or started elsewhere")
        self._settle(user)
        usage = self._usage(user)
        lease.playing = playing and usage["remaining_seconds"] > 0
        lease.expires_at = now + timedelta(seconds=min(10, usage["remaining_seconds"]))
        return usage

    def stop(self, user, lease_id):
        lease = self.db.get(PlaybackLease, user.id)
        if lease and lease.id == lease_id:
            self._settle(user)
            self.db.delete(lease)


class StartInput(BaseModel):
    video_id: UUID


class HeartbeatInput(BaseModel):
    playing: bool


@router.get("/usage")
def usage(request: Request):
    with account_transaction(request) as (service, auth):
        return PlaybackService(service.db).usage(auth.user)


@router.post("")
def start(body: StartInput, request: Request):
    with account_transaction(request) as (service, auth):
        playback = PlaybackService(service.db)
        lease = playback.start(auth.user, body.video_id)
        return {"id": lease.id.hex, "remaining_seconds": playback._usage(auth.user)["remaining_seconds"], "heartbeat_seconds": 5}


@router.post("/{lease_id}")
def heartbeat(lease_id: UUID, body: HeartbeatInput, request: Request):
    with account_transaction(request) as (service, auth):
        return PlaybackService(service.db).heartbeat(auth.user, lease_id, body.playing)


@router.delete("/{lease_id}", status_code=204)
def stop(lease_id: UUID, request: Request):
    with account_transaction(request) as (service, auth):
        PlaybackService(service.db).stop(auth.user, lease_id)


def validate_stream(db, user_id, media_id, playback_id):
    """Require a current owner-bound grant before opening media storage."""
    try:
        identifier = UUID(str(playback_id))
    except (ValueError, TypeError):
        raise HTTPException(403, "Start playback to access this video") from None
    lease = db.get(PlaybackLease, user_id)
    if lease is None or lease.id != identifier or lease.media_id != media_id or lease.expires_at <= datetime.now(UTC):
        raise HTTPException(403, "Playback unavailable")
    user = db.get(User, user_id)
    if user is None or user.status != "active":
        raise HTTPException(403, "Playback unavailable")
    service = PlaybackService(db)
    usage = service._usage(user)
    elapsed = max(0, (min(service.clock(), lease.expires_at) - lease.last_report_at).total_seconds()) if lease.playing else 0
    if usage["remaining_seconds"] <= elapsed:
        raise HTTPException(403, "Viewing allowance reached")
