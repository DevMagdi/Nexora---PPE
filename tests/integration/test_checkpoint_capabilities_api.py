"""What the loaded weights can and cannot do is stated, not inferred from a zero.

The shipped checkpoint emits no negative class for gloves, boots or goggles, so those
three rules can never raise an alert with it. A rule that can never fire looks on screen
exactly like a rule that fires and finds nothing, which on a safety dashboard is the
difference between a quiet site and a dead feature. So the API answers it per rule, and a
camera save says which of the enabled rules these weights cannot raise - accepted, not
refused, because a site may keep a rule set for the checkpoint it installs later.
"""

from __future__ import annotations

from app.core.ppe import CANONICAL_CLASS_NAMES, SHIPPED_MODEL_CLASSES, canonical_class_name


class ShippedWeightsDetector:
    """A detector shaped exactly like `PPEDetector`: emitted names plus the canonical map.

    The real detector keeps the checkpoint's own names on `checkpoint_class_names` and the
    six canonical ones on `class_names`; a double that only sets `class_names` to the raw
    vocabulary would pass while the live path reported an empty drop set.
    """

    def __init__(self, names: dict[int, str] | None = None) -> None:
        raw = names or dict(enumerate(SHIPPED_MODEL_CLASSES))
        self.checkpoint_class_names = raw
        self.class_names = {
            class_id: canonical
            for class_id, name in raw.items()
            if (canonical := canonical_class_name(name))
        }
        self.model_identity = {
            "loaded": True,
            "filename": "ppe.pt",
            "path": "ppe.pt",
            "sha256": "8ea2dc10d56f66b3b5adb80fc5094ac6b33f569068ac101852b209bd0df85266",
            "size_bytes": 52048402,
            "backend": "torch",
            "classes": {str(key): name for key, name in self.class_names.items()},
            "pin": {"configured": False, "sha256": None, "enforced": False, "matched": None},
        }

    def detect(self, frame):  # pragma: no cover - these tests never infer
        return []


async def test_meta_names_the_rules_these_weights_cannot_raise(test_client):
    test_client._transport.app.state.detector = ShippedWeightsDetector()

    body = (await test_client.get("/api/v1/meta/system")).json()

    assert body["capabilities_known"] is True
    assert body["supported_negative_rules"] == ["helmet", "vest"]
    assert body["rules_that_cannot_alert"] == ["gloves", "boots", "goggles"]
    assert body["rules_that_cannot_display"] == ["boots", "goggles"]
    assert len(body["checkpoint_classes"]) == 25
    # The classes the export has no output for at all are named, not called unmeasured.
    assert set(body["missing_product_classes"]) >= {
        "NO-Gloves",
        "Safety Boots",
        "NO-Boot",
        "Goggles",
        "NO-Goggles",
    }
    assert "Excavator" in body["dropped_checkpoint_classes"]
    assert body["undeclared_checkpoint_classes"] == []
    rules = {item["key"]: item for item in body["rules"]}
    assert rules["helmet"]["can_alert"] is True
    assert rules["gloves"]["positive_supported"] is True
    assert rules["gloves"]["can_alert"] is False
    assert rules["boots"]["positive_supported"] is False


async def test_meta_says_nothing_about_capability_without_a_real_detector(test_client):
    """A test double has no class map; the endpoint must not invent one."""
    body = (await test_client.get("/api/v1/meta/system")).json()

    assert body["capabilities_known"] is False
    assert body["rules_that_cannot_alert"] == []


async def test_saving_a_camera_with_a_rule_these_weights_cannot_raise_says_so(test_client):
    test_client._transport.app.state.detector = ShippedWeightsDetector()

    created = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "Gate 4",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.20/live",
            "enabled_classes": ["helmet", "vest", "boots"],
        },
    )

    assert created.status_code == 201, created.text
    camera = created.json()
    # Accepted, never refused: the setting is kept for the checkpoint a site installs later.
    assert camera["enabled_classes"] == ["helmet", "vest", "boots"]
    assert camera["rules_the_checkpoint_cannot_raise"] == ["boots"]

    # And a reload keeps saying it, because the screen reads the camera, not the save.
    reloaded = (await test_client.get(f"/api/v1/cameras/{camera['id']}")).json()
    assert reloaded["rules_the_checkpoint_cannot_raise"] == ["boots"]

    listed = (await test_client.get("/api/v1/cameras")).json()
    assert listed[0]["rules_the_checkpoint_cannot_raise"] == ["boots"]


async def test_updating_the_rules_reports_the_new_unsupported_set(test_client):
    test_client._transport.app.state.detector = ShippedWeightsDetector()
    created = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "Gate 5",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.21/live",
            "enabled_classes": ["helmet"],
        },
    )
    camera = created.json()
    assert camera["rules_the_checkpoint_cannot_raise"] == []

    updated = await test_client.put(
        f"/api/v1/cameras/{camera['id']}",
        json={"enabled_classes": ["helmet", "gloves", "goggles"]},
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["rules_the_checkpoint_cannot_raise"] == ["gloves", "goggles"]


async def test_a_checkpoint_that_can_raise_every_rule_flags_nothing(test_client):
    test_client._transport.app.state.detector = ShippedWeightsDetector(
        dict(enumerate(CANONICAL_CLASS_NAMES))
    )

    created = await test_client.post(
        "/api/v1/cameras",
        json={
            "name": "Gate 6",
            "source_type": "rtsp",
            "source_uri": "rtsp://192.168.10.22/live",
            "enabled_classes": ["helmet", "vest", "gloves", "boots", "goggles"],
        },
    )

    assert created.status_code == 201, created.text
    assert created.json()["rules_the_checkpoint_cannot_raise"] == []
