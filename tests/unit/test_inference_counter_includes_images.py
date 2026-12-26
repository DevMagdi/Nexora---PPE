"""The completed counter counts detections, including the ones that skip the camera queue.

An uploaded image is detected on the request path, so it never touches the queue that camera
frames compete in. The counter was documented as camera frames only, which made a number the
console shows mean less than its name.
"""

from __future__ import annotations


async def test_an_uploaded_image_is_a_completed_inference():
    from app.core.inference_queue import InferenceQueue

    queue = InferenceQueue(lambda frame: [])
    assert queue.stats()["completed"] == 0

    queue.note_external_inference()

    assert queue.stats()["completed"] == 1
    # The queue's own numbers stay the queue's: nothing was in flight or dropped.
    assert queue.stats()["in_flight"] == 0
    assert queue.stats()["dropped"] == 0
