from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from app import main

TOKEN = {"X-Service-Token": "test-secret"}


@pytest.fixture(scope="module")
def client():
    # Entering the context runs lifespan, which loads the model.
    with TestClient(main.app) as instance:
        yield instance


def test_healthz_is_always_alive(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "alive"


def test_readyz_is_ready_once_lifespan_has_run(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_readyz_is_503_while_models_load(client, monkeypatch):
    monkeypatch.setattr(main, "_engine", None)
    assert client.get("/readyz").status_code == 503
    # Liveness must stay up while readiness is down.
    assert client.get("/healthz").status_code == 200


def test_missing_token_is_401(client, sample):
    response = client.post(
        "/v1/scan", files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")}
    )
    assert response.status_code == 401


def test_wrong_token_is_401(client, sample):
    response = client.post(
        "/v1/scan",
        headers={"X-Service-Token": "not-the-secret"},
        files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")},
    )
    assert response.status_code == 401


def test_scan_returns_fields_and_blocks(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "ok"
    assert body["fields"]["surname"]["value"] == "DELA CRUZ"
    # Blocks travel alongside fields: the overlay needs them, and so does
    # debugging a missed extraction.
    assert body["blocks"]


def test_blurry_scan_is_rejected_with_a_reason(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("blurry.jpg", sample("blurry.jpg"), "image/jpeg")},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["status"] == "rejected"
    assert body["quality"]["reasons"] == ["image_too_blurry"]


def test_base64_endpoint_accepts_a_data_url(client, sample):
    encoded = base64.b64encode(sample("good.jpg")).decode()
    response = client.post(
        "/v1/scan/base64",
        headers=TOKEN,
        json={"image": f"data:image/jpeg;base64,{encoded}"},
    )
    assert response.status_code == 200
    assert response.json()["fields"]["surname"]["value"] == "DELA CRUZ"


def test_base64_endpoint_rejects_garbage(client):
    response = client.post(
        "/v1/scan/base64", headers=TOKEN, json={"image": "not base64 at all"}
    )
    assert response.status_code == 400


def test_oversized_upload_is_413(client, monkeypatch, settings):
    monkeypatch.setattr(settings, "max_upload_bytes", 128)
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("good.jpg", b"x" * 1024, "image/jpeg")},
    )
    assert response.status_code == 413


def test_undecodable_upload_is_400(client):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("junk.jpg", b"definitely not an image", "image/jpeg")},
    )
    assert response.status_code == 400


def test_cors_allows_the_vite_dev_origin(client):
    response = client.options(
        "/v1/scan",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Service-Token",
        },
    )
    assert response.status_code == 200
    assert (
        response.headers["access-control-allow-origin"] == "http://localhost:5173"
    )


def test_document_catalog_lists_the_types_and_their_fields(client):
    response = client.get("/v1/document-types", headers=TOKEN)
    assert response.status_code == 200

    body = response.json()
    by_id = {doc["id"]: doc for doc in body["document_types"]}
    assert "philhealth" in by_id
    assert body["default_id"] == "generic"

    # The picker and the review form are both driven from this, so it has to
    # carry field order and labels, not just names.
    names = [f["name"] for f in by_id["philhealth"]["fields"]]
    assert names[0] == "philhealth_pin"
    assert by_id["philhealth"]["fields"][0]["label"] == "PhilHealth number (PIN)"


def test_document_catalog_needs_the_service_token(client):
    assert client.get("/v1/document-types").status_code == 401


def test_scan_defaults_to_the_generic_type(client, sample):
    response = client.post(
        "/v1/scan", headers=TOKEN,
        files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")},
    )
    assert response.json()["document_type"] == "generic"


def test_scan_honours_the_declared_document_type(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")},
        data={"document_type": "philhealth"},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["document_type"] == "philhealth"
    assert body["document_label"] == "PhilHealth ID"
    assert "surname" not in body["fields"]
    assert "philhealth_pin" in body["fields"]


def test_unknown_document_type_is_400_not_a_silent_fallback(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={"file": ("good.jpg", sample("good.jpg"), "image/jpeg")},
        data={"document_type": "not-a-real-id"},
    )
    assert response.status_code == 400
    assert "unknown document_type" in response.json()["detail"]


def test_base64_endpoint_accepts_a_document_type(client, sample):
    encoded = base64.b64encode(sample("good.jpg")).decode()
    response = client.post(
        "/v1/scan/base64",
        headers=TOKEN,
        json={"image": encoded, "document_type": "philhealth"},
    )
    assert response.status_code == 200
    assert response.json()["document_type"] == "philhealth"
