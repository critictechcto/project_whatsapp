"""File signatures for inbox uploads: MP4 video needs a known MP4 brand; M4A audio keeps working."""

import pytest

from apps.inbox import media


def ftyp(brand: bytes) -> bytes:
    return b"\x00\x00\x00\x18ftyp" + brand + b"\x00" * 16


@pytest.mark.parametrize(
    "brand",
    [b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash"],
)
def test_known_mp4_brands_are_video(brand):
    assert media._signature_matches("video/mp4", ftyp(brand)) is True


@pytest.mark.parametrize("brand", [b"qt  ", b"3gp4", b"M4A ", b"heic", b"xxxx"])
def test_other_brands_are_not_mp4_video(brand):
    assert media._signature_matches("video/mp4", ftyp(brand)) is False


def test_m4a_audio_and_3gpp_video_still_pass():
    assert media._signature_matches("audio/mp4", ftyp(b"M4A ")) is True
    assert media._signature_matches("video/3gpp", ftyp(b"3gp4")) is True
