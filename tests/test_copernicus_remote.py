from pathlib import Path

import numpy as np
import pytest

from src.io import copernicus_auth
from src.io import s2_reader


def test_get_copernicus_access_token_prefers_inline_token(tmp_path):
    token = copernicus_auth.get_copernicus_access_token(
        env={"COPERNICUS_ACCESS_TOKEN": "inline-token"},
        env_path=tmp_path / ".env.copernicus",
        force_refresh=True,
    )

    assert token == "inline-token"


def test_get_copernicus_access_token_reads_project_env_file(tmp_path):
    env_path = tmp_path / ".env.copernicus"
    env_path.write_text(
        "\n".join(
            [
                "COPERNICUS_USERNAME=test-user",
                "COPERNICUS_PASSWORD=test-pass",
                "COPERNICUS_CLIENT_ID=cdse-public",
            ]
        ),
        encoding="utf-8",
    )
    captured = {}

    class DummyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"access_token": "fetched-token", "expires_in": 3600}

    def fake_post(url, data, timeout):
        captured["url"] = url
        captured["data"] = data
        captured["timeout"] = timeout
        return DummyResponse()

    token = copernicus_auth.get_copernicus_access_token(
        env={},
        env_path=env_path,
        request_post=fake_post,
        force_refresh=True,
    )

    assert token == "fetched-token"
    assert captured["url"] == copernicus_auth.COPERNICUS_TOKEN_URL
    assert captured["data"]["username"] == "test-user"
    assert captured["data"]["password"] == "test-pass"
    assert captured["data"]["client_id"] == "cdse-public"


def test_get_copernicus_access_token_requires_credentials(tmp_path):
    with pytest.raises(RuntimeError, match="COPERNICUS_ACCESS_TOKEN"):
        copernicus_auth.get_copernicus_access_token(
            env={},
            env_path=tmp_path / ".env.copernicus",
            force_refresh=True,
        )


def test_read_band_remote_adds_copernicus_auth_header(monkeypatch):
    captured = {}

    class DummyDataset:
        count = 1

        def __init__(self):
            self.profile = {
                "driver": "JP2OpenJPEG",
                "height": 2,
                "width": 2,
                "transform": None,
                "crs": "EPSG:32648",
            }

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, index, window=None, out_shape=None, resampling=None):
            return np.ones((2, 2), dtype=np.uint16)

    class DummyResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size):
            yield b"dummy jp2 bytes"

    def fake_get(url, headers, stream, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["stream"] = stream
        captured["timeout"] = timeout
        return DummyResponse()

    monkeypatch.setattr(s2_reader, "get_copernicus_access_token", lambda force_refresh=False: "secret-token")
    monkeypatch.setattr(s2_reader.requests, "get", fake_get)
    monkeypatch.setattr(s2_reader.rasterio, "open", lambda href: DummyDataset())

    data, profile = s2_reader.read_band_remote(
        {
            "B03": (
                "https://zipper.dataspace.copernicus.eu/odata/v1/Products(x)"
                "/Nodes(sample.SAFE)/Nodes(file.jp2)/$value"
            )
        },
        "B03",
    )

    assert data.shape == (2, 2)
    assert profile["driver"] == "JP2OpenJPEG"
    assert captured["headers"]["Authorization"] == "Bearer secret-token"
    assert captured["stream"] is True


def test_get_band_profile_remote_skips_auth_for_public_assets(monkeypatch):
    captured = {}

    class DummyEnv:
        def __init__(self, **kwargs):
            captured["env"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class DummyDataset:
        def __init__(self):
            self.profile = {"driver": "GTiff", "height": 4, "width": 4}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def fail_if_called():
        raise AssertionError("Copernicus token helper should not be used for public assets.")

    monkeypatch.setattr(s2_reader, "get_copernicus_access_token", fail_if_called)
    monkeypatch.setattr(s2_reader.rasterio, "Env", DummyEnv)
    monkeypatch.setattr(s2_reader.rasterio, "open", lambda href: DummyDataset())

    profile = s2_reader.get_band_profile_remote(
        {"B03": "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/file.tif"},
        "B03",
    )

    assert profile["driver"] == "GTiff"
    assert "GDAL_HTTP_HEADERS" not in captured["env"]
