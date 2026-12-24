"""Tests for request cleanup, callback styles, API key validation and Spotify web URLs."""

import asyncio
import functools
from importlib.resources import files

import pytest

from spicetify import (
    AlbumInfo,
    ArtistInfo,
    PlaybackContext,
    PlayerState,
    RequestTimeoutError,
    SpotifyServer,
    TrackInfo,
)


class SilentWebSocket:
    """A connection that accepts every message but never answers."""

    def __init__(self, block_send: bool = False) -> None:
        self.block_send = block_send

    async def send(self, _message: str) -> None:
        if self.block_send:
            await asyncio.Event().wait()


# --- API key ---


def test_empty_api_key_is_rejected():
    # The extension sends no token for an empty key, so this could never connect.
    with pytest.raises(ValueError, match="api_key"):
        SpotifyServer(api_key="")


# --- Request cleanup ---


async def test_cancelled_request_is_forgotten():
    server = SpotifyServer()
    server.websocket = SilentWebSocket()

    task = asyncio.create_task(server.play())
    await asyncio.sleep(0)
    assert len(server._pending_requests) == 1

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert server._pending_requests == {}


async def test_timeout_covers_a_blocked_send():
    server = SpotifyServer()
    server.websocket = SilentWebSocket(block_send=True)

    from spicetify.models import _PlayRequest

    with pytest.raises(RequestTimeoutError):
        await asyncio.wait_for(server._send_command(_PlayRequest(), timeout=0.05), timeout=1)
    assert server._pending_requests == {}


async def test_get_volume_is_rounded_like_player_state(monkeypatch):
    server = SpotifyServer()

    async def respond(_request):
        return {"payload": {"level": 0.57}}

    monkeypatch.setattr(server, "_send_command", respond)

    assert await server.get_volume() == 57.0
    assert PlayerState.from_payload({"volume": 0.57}).volume == 57.0


# --- Callback styles ---


async def test_async_callbacks_that_are_not_plain_coroutine_functions():
    server = SpotifyServer()
    seen = []

    async def handler(tag: str, state: PlayerState) -> None:
        seen.append((tag, state.volume))

    class CallableHandler:
        async def __call__(self, state: PlayerState) -> None:
            seen.append(("object", state.volume))

    server.on_state_changed(functools.partial(handler, "partial"))
    server.on_state_changed(lambda state: handler("lambda", state))
    server.on_state_changed(CallableHandler())

    await server._dispatch_event("VolumeChanged", {"volume": 0.5})
    await asyncio.sleep(0.01)

    assert sorted(seen) == [("lambda", 50.0), ("object", 50.0), ("partial", 50.0)]


async def test_on_buffering_changed():
    server = SpotifyServer()
    seen = []
    server.on_buffering_changed(lambda state: seen.append(state.event_name))

    await server._dispatch_event("BufferingChanged", {"volume": 0.5})

    assert seen == ["BufferingChanged"]


# --- Web URLs ---


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("spotify:track:abc", "https://open.spotify.com/track/abc"),
        ("spotify:episode:abc", "https://open.spotify.com/episode/abc"),
        ("spotify:local:Artist:Album:Title:221", None),
        ("", None),
    ],
)
def test_track_url(uri, expected):
    assert TrackInfo(uri=uri, title="", duration_ms=0, artists=[]).url == expected


def test_album_and_artist_urls_follow_the_uri_type():
    assert AlbumInfo(name="", uri="spotify:album:a").url == "https://open.spotify.com/album/a"
    assert AlbumInfo(name="", uri="spotify:show:s").url == "https://open.spotify.com/show/s"
    assert ArtistInfo(name="", uri="spotify:artist:a").url == "https://open.spotify.com/artist/a"
    assert ArtistInfo(name="", uri="").url is None


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("spotify:playlist:p", "https://open.spotify.com/playlist/p"),
        ("spotify:user:someone:playlist:p", "https://open.spotify.com/playlist/p"),
        ("spotify:user:someone:collection", "https://open.spotify.com/collection/tracks"),
        ("spotify:collection:tracks", "https://open.spotify.com/collection/tracks"),
        ("spotify:user:someone", "https://open.spotify.com/user/someone"),
        (None, None),
    ],
)
def test_context_url(uri, expected):
    assert PlaybackContext(uri=uri).url == expected


# --- Packaging ---


def test_package_ships_type_information():
    assert files("spicetify").joinpath("py.typed").is_file()
