from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from bot.models.base import Base, UTCDateTime, string_enum, utcnow
from bot.models.enums import DownloadStatus, Platform


class DownloadHistory(Base):
    __tablename__ = "download_history"
    __table_args__ = (
        Index("ix_download_history_cache", "url_hash", "status", "created_at"),
        Index("ix_download_history_user_id_created_at", "user_id", "created_at"),
        Index("ix_download_history_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    platform: Mapped[Platform] = mapped_column(string_enum(Platform, "platform"))
    url: Mapped[str] = mapped_column(String(2048))
    url_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[DownloadStatus] = mapped_column(
        string_enum(DownloadStatus, "download_status"), default=DownloadStatus.PENDING
    )
    # True when served from an earlier row's file_ids; such rows never feed the cache.
    from_cache: Mapped[bool] = mapped_column(default=False)
    error_code: Mapped[str | None] = mapped_column(String(32))
    media: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    total_size: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
