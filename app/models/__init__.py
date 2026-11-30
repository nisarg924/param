"""Importing this package registers every table on Base.metadata."""

from app.models.application import Application
from app.models.chat import ChatMessage, OnboardingSession, PendingAction, ProcessedWebhook
from app.models.job import AlertDelivery, Job, SavedJob
from app.models.preference import Preference
from app.models.user import ConsentRecord, OtpCode, RefreshToken, User

__all__ = [
    "AlertDelivery",
    "Application",
    "ChatMessage",
    "ConsentRecord",
    "Job",
    "OnboardingSession",
    "OtpCode",
    "PendingAction",
    "Preference",
    "ProcessedWebhook",
    "RefreshToken",
    "SavedJob",
    "User",
]
