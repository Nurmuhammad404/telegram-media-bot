"""Enumerations shared by models and services."""

from enum import StrEnum


class Platform(StrEnum):
    INSTAGRAM = "instagram"
    TIKTOK = "tiktok"
    YOUTUBE = "youtube"


class FileType(StrEnum):
    VIDEO = "video"
    DOCUMENT = "document"


class AdminRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"


class DownloadStatus(StrEnum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
