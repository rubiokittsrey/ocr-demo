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
    # carry field order and labels, not just names. The order is the canonical
    # one, limited to what this card carries: it prints one name line, no
    # nationality and no height, and its PIN fills no canonical slot, so the
    # PIN follows the block rather than leading it.
    names = [f["name"] for f in by_id["philhealth"]["fields"]]
    assert names == ["full_name", "address", "birthdate", "sex", "philhealth_pin"]
    by_name = {f["name"]: f for f in by_id["philhealth"]["fields"]}
    assert by_name["philhealth_pin"]["label"] == "PhilHealth number (PIN)"


def test_document_catalog_carries_the_licence_and_its_field_order(client):
    body = client.get("/v1/document-types", headers=TOKEN).json()
    licence = {doc["id"]: doc for doc in body["document_types"]}["drivers_license"]

    assert licence["label"] == "Driver's License"
    names = [f["name"] for f in licence["fields"]]
    # The canonical order. The card prints one name line, but it is answered
    # split, so the name slots are filled — all but the suffix — and the line
    # itself is not offered.
    assert "full_name" not in names
    assert names[:13] == [
        "first_name",
        "middle_name",
        "last_name",
        "address",
        "birthdate",
        "sex",
        "nationality",
        "height_cm",
        "weight_kg",
        "blood_type",
        "emergency_name",
        "emergency_address",
        "emergency_phone",
    ]
    # Then what the card carries that the canonical order has no slot for, in
    # the order the card prints it.
    assert names[13] == "license_no"
    assert "dl_codes" in names
    # Weight and height are blank on plenty of genuine cards.
    optional = {f["name"] for f in licence["fields"] if not f["required"]}
    assert {"weight_kg", "height_cm", "address", "middle_name"} <= optional


def test_catalog_says_which_types_are_captured_twice(client):
    body = client.get("/v1/document-types", headers=TOKEN).json()
    by_id = {doc["id"]: doc for doc in body["document_types"]}

    licence = by_id["drivers_license"]
    assert licence["has_back"] is True
    assert licence["back_guidance"]
    # The canonical order interleaves the two faces — the emergency contact is
    # printed on the back but belongs in the middle of the record — so a field
    # says which capture it came from rather than being grouped by it.
    sides = {f["name"]: f["side"] for f in licence["fields"]}
    assert sides["last_name"] == "front"
    assert sides["emergency_phone"] == "back"
    assert sides["serial_number"] == "back"

    # A front-only type says so, and every field on it is a front field.
    assert by_id["philhealth"]["has_back"] is False
    assert {f["side"] for f in by_id["philhealth"]["fields"]} == {"front"}


def test_scan_accepts_both_faces_in_one_request(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={
            "file": ("front.jpg", sample("drivers_license.jpg"), "image/jpeg"),
            "file_back": (
                "back.jpg",
                sample("drivers_license_back.jpg"),
                "image/jpeg",
            ),
        },
        data={"document_type": "drivers_license"},
    )
    assert response.status_code == 200

    body = response.json()
    assert body["fields"]["serial_number"]["value"] == "512340987"
    assert body["fields"]["serial_number"]["side"] == "back"
    assert body["back_blocks"]
    assert body["back_quality"]["passed"] is True


def test_a_back_sent_for_a_front_only_type_is_400_not_ignored(client, sample):
    """Silently dropping it would hide a client sending the wrong thing."""
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={
            "file": ("front.jpg", sample("philhealth.jpg"), "image/jpeg"),
            "file_back": ("back.jpg", sample("good.jpg"), "image/jpeg"),
        },
        data={"document_type": "philhealth"},
    )
    assert response.status_code == 400
    assert "front-only" in response.json()["detail"]


def test_base64_endpoint_accepts_a_back(client, sample):
    response = client.post(
        "/v1/scan/base64",
        headers=TOKEN,
        json={
            "image": base64.b64encode(sample("drivers_license.jpg")).decode(),
            "image_back": base64.b64encode(
                sample("drivers_license_back.jpg")
            ).decode(),
            "document_type": "drivers_license",
        },
    )
    assert response.status_code == 200
    assert response.json()["fields"]["serial_number"]["value"] == "512340987"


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


def test_document_catalog_carries_the_national_id(client):
    body = client.get("/v1/document-types", headers=TOKEN).json()
    philsys = {doc["id"]: doc for doc in body["document_types"]}["philsys"]

    assert philsys["label"] == "Philippine National ID"
    assert philsys["has_back"] is True
    # The canonical order. This is the one type that prints the name in parts,
    # so it is the one where the first four slots are all filled.
    names = [f["name"] for f in philsys["fields"]]
    assert names[:9] == [
        "given_names",
        "middle_name",
        "last_name",
        "suffix",
        "address",
        "place_of_birth",
        "birthdate",
        "sex",
        "blood_type",
    ]
    # The card number, the issue date and the marital status have no canonical
    # slot, so they follow in the order the card prints them.
    assert names[9:] == ["pcn", "date_issued", "marital_status"]
    # The suffix is carried by the QR and printed nowhere, so it can only ever
    # arrive on a two-sided scan.
    optional = {f["name"] for f in philsys["fields"] if not f["required"]}
    assert {"suffix", "middle_name", "marital_status", "blood_type"} <= optional
    # The reviewer is told the QR is worth getting in frame.
    assert "QR" in philsys["back_guidance"]


def test_scan_returns_the_national_id_s_qr_fields_over_http(client, sample):
    response = client.post(
        "/v1/scan",
        headers=TOKEN,
        files={
            "file": ("front.jpg", sample("philsys.jpg"), "image/jpeg"),
            "file_back": ("back.jpg", sample("philsys_back.jpg"), "image/jpeg"),
        },
        data={"document_type": "philsys"},
    )
    assert response.status_code == 200

    body = response.json()
    assert "qr_read" in body["notes"]
    # Read from the back's QR, but it is the front the reviewer should be shown
    # to check it against.
    assert body["fields"]["pcn"]["value"] == "3921-4408-7716-2085"
    assert body["fields"]["pcn"]["source"] == "barcode"
    assert body["fields"]["pcn"]["side"] == "front"
    assert body["fields"]["pcn"]["block_ids"] == []
