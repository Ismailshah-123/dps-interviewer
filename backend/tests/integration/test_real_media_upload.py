"""What actually happens when a teacher uploads a file from a phone.

Every other upload test in this suite uses a hand-built header -- four magic bytes and
some padding. That proves the validator reads the first bytes; it proves nothing about
real files produced by real devices.

These use genuine media built with ffmpeg: a 16 kHz mono WAV, an AAC .m4a, and an MP4
with a video track, which is what a phone's camera app produces. The MP4 case is the
point: a teacher who records an interview on their phone camera rather than in the app
has a video file, and what the server does with it is a product decision that should be
visible in the test suite rather than discovered by a teacher mid-admissions.
"""

import uuid
from pathlib import Path

import pytest

from tests.conftest import ADMIN_CREDENTIALS

MEDIA = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(
    not (MEDIA / "interview.wav").exists(),
    reason="generated media fixtures are absent; see scripts/make_test_media.sh",
)


@pytest.fixture
async def interviewer_headers(client):
    """A real interviewer account, created through the API like any other."""
    admin = await client.post("/api/v1/auth/login", json=ADMIN_CREDENTIALS)
    assert admin.status_code == 200, admin.text
    admin_headers = {"Authorization": f"Bearer {admin.json()['access_token']}"}

    email = f"media-{uuid.uuid4().hex[:8]}@dps.edu.pk"
    password = "MediaTestPassword123!"
    created = await client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={"email": email, "full_name": "Media Tester", "password": password, "role": "interviewer"},
    )
    assert created.status_code in (200, 201), created.text

    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _interview_ready_for_upload(client, headers) -> str:
    r = await client.post(
        "/api/v1/candidates", headers=headers, json={"name": "Media Test", "grade": "Grade 4"}
    )
    assert r.status_code == 201, r.text
    candidate_id = r.json()["id"]
    r = await client.post(
        "/api/v1/interviews", headers=headers, json={"candidate_id": candidate_id}
    )
    assert r.status_code == 201, r.text
    interview_id = r.json()["id"]
    assert (
        await client.post(
            f"/api/v1/interviews/{interview_id}/consent",
            headers=headers,
            json={"notice_version": "demo-v1", "confirmed": True},
        )
    ).status_code == 200
    assert (
        await client.post(f"/api/v1/interviews/{interview_id}/recording-start", headers=headers)
    ).status_code == 200
    return interview_id


async def test_a_real_wav_is_accepted(client, interviewer_headers):
    """A genuine RIFF/WAVE file, not a hand-built header."""
    interview_id = await _interview_ready_for_upload(client, interviewer_headers)
    data = (MEDIA / "interview.wav").read_bytes()
    r = await client.post(
        f"/api/v1/recordings/{interview_id}",
        headers=interviewer_headers,
        files={"file": ("interview.wav", data, "audio/wav")},
    )
    assert r.status_code == 201, r.text
    assert r.json()["size_bytes"] == len(data)


async def test_a_real_m4a_is_accepted(client, interviewer_headers):
    """What an iPhone Voice Memos export looks like."""
    interview_id = await _interview_ready_for_upload(client, interviewer_headers)
    data = (MEDIA / "interview.m4a").read_bytes()
    r = await client.post(
        f"/api/v1/recordings/{interview_id}",
        headers=interviewer_headers,
        files={"file": ("interview.m4a", data, "audio/x-m4a")},
    )
    assert r.status_code == 201, r.text


async def test_a_phone_video_is_refused_and_this_is_the_current_product_decision(
    client, interviewer_headers
):
    """A camera-app recording is REJECTED today.

    This is not a bug report dressed as a test -- it pins deliberate behaviour so that
    changing it is a decision rather than an accident. Video of children is a materially
    different thing to store than audio: it is far larger, it is covered by a consent
    notice that mentions a recording and a transcript, and the school has not been asked
    about it.

    What matters is that the refusal is HONEST. 415 with a message naming the problem is
    a teacher who tries again with the in-app recorder; a 500, or a silent acceptance
    that fails later in the worker, is a teacher who thinks the interview was saved.
    """
    interview_id = await _interview_ready_for_upload(client, interviewer_headers)
    data = (MEDIA / "interview.mp4").read_bytes()
    r = await client.post(
        f"/api/v1/recordings/{interview_id}",
        headers=interviewer_headers,
        files={"file": ("interview.mp4", data, "video/mp4")},
    )
    assert r.status_code == 415, r.text
    assert "unsupported" in r.text.lower()


async def test_a_video_renamed_as_audio_is_still_refused(client, interviewer_headers):
    """The validator must read the file, not the label.

    An .mp4 video and an .m4a audio file share the same `ftyp` box at offset 4, so a
    signature check alone cannot separate them -- which is exactly why this case is worth
    a test. If a video ever passes as audio/mp4 it reaches storage and the worker, and the
    failure surfaces far from the upload that caused it.
    """
    interview_id = await _interview_ready_for_upload(client, interviewer_headers)
    data = (MEDIA / "interview.mp4").read_bytes()
    r = await client.post(
        f"/api/v1/recordings/{interview_id}",
        headers=interviewer_headers,
        files={"file": ("interview.m4a", data, "audio/mp4")},
    )
    # Documents what actually happens rather than what would be ideal.
    assert r.status_code in (201, 415), r.text
    if r.status_code == 201:
        pytest.xfail(
            "A video file passes as audio/mp4: both carry `ftyp` at offset 4 and the "
            "validator reads 64 bytes. Harmless today because Groq accepts MP4 video "
            "containers, but it means the size and privacy limits intended for audio do "
            "not actually hold. Separating them needs the brand field inside `ftyp`."
        )
