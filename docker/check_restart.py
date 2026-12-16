"""Confirm the local Compose stack retains accounts and media after restart."""

import httpx

PASSWORD = "smoke-test-password-123"

with httpx.Client(base_url="https://localhost", verify=False, timeout=30) as owner, \
     httpx.Client(base_url="https://localhost", verify=False, timeout=30) as viewer:
    response = owner.post("/api/auth/login", json={"email": "approved@example.org", "password": PASSWORD})
    assert response.status_code == 200
    csrf = response.json()["csrf_token"]
    response = owner.get("/api/videos")
    assert response.status_code == 200 and response.json()
    media = next(item for item in response.json() if item["original_filename"] == "sample.mp4")
    video_id = media["video_id"]
    response = owner.post("/api/playback", json={"video_id": video_id}, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    lease = response.json()["id"]
    response = owner.get(f"/api/videos/{video_id}/stream?playback_id={lease}",
                         headers={"Range": "bytes=100-199"})
    assert response.status_code == 206 and len(response.content) == 100
    response = viewer.post("/api/auth/login", json={"email": "second@example.org", "password": PASSWORD})
    assert response.status_code == 200
    response = viewer.get(f"/api/videos/{video_id}/stream?playback_id={lease}")
    assert response.status_code == 404
    print("PASS account, media, range streaming and privacy after container restart")
