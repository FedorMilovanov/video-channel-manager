from __future__ import annotations

from video_channel_manager.telegram_multichannel_transport import (
    GenericMessagePayload,
    GenericPhotoPayload,
    GenericRichMediaMessagePayload,
    GenericRichMessagePayload,
    GenericRichPhotoPayload,
    GenericPollPayload,
    GenericIllustratedQuizPayload,
    GenericTrainerQuizPayload,
)
from video_channel_manager.telegram_multichannel_audio import GenericAudioPayload
from video_channel_manager.telegram_multichannel_video import GenericVideoPayload

GenericProviderPayload = (
    GenericRichMediaMessagePayload
    | GenericRichMessagePayload
    | GenericMessagePayload
    | GenericPollPayload
    | GenericIllustratedQuizPayload
    | GenericTrainerQuizPayload
    | GenericPhotoPayload
    | GenericRichPhotoPayload
    | GenericVideoPayload
    | GenericAudioPayload
)

__all__ = [
    "GenericMessagePayload",
    "GenericRichMediaMessagePayload",
    "GenericRichMessagePayload",
    "GenericPhotoPayload",
    "GenericRichPhotoPayload",
    "GenericPollPayload",
    "GenericIllustratedQuizPayload",
    "GenericTrainerQuizPayload",
    "GenericProviderPayload",
    "GenericVideoPayload",
    "GenericAudioPayload",
]
