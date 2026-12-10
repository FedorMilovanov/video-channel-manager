from __future__ import annotations

from video_channel_manager.telegram_multichannel_transport import (
    GenericMessagePayload,
    GenericPhotoPayload,
    GenericRichPhotoPayload,
    GenericPollPayload,
    GenericIllustratedQuizPayload,
)
from video_channel_manager.telegram_multichannel_audio import GenericAudioPayload
from video_channel_manager.telegram_multichannel_video import GenericVideoPayload

GenericProviderPayload = (
    GenericMessagePayload
    | GenericPollPayload
    | GenericIllustratedQuizPayload
    | GenericPhotoPayload
    | GenericRichPhotoPayload
    | GenericVideoPayload
    | GenericAudioPayload
)

__all__ = [
    "GenericMessagePayload",
    "GenericPhotoPayload",
    "GenericRichPhotoPayload",
    "GenericPollPayload",
    "GenericIllustratedQuizPayload",
    "GenericProviderPayload",
    "GenericVideoPayload",
    "GenericAudioPayload",
]
