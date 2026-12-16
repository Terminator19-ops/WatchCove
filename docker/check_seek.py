"""Decode a frame after seeking through the local HTTPS media endpoint."""

import subprocess

import httpx


with httpx.Client(base_url="https://localhost", verify=False, timeout=30) as client:
    login = client.post("/api/auth/login", json={"email": "approved@example.org",
                                                  "password": "smoke-test-password-123"})
    assert login.status_code == 200
    media = next(item for item in client.get("/api/videos").json()
                 if item["original_filename"] == "sample.mp4")
    playback = client.post("/api/playback", json={"video_id": media["video_id"]},
                           headers={"X-CSRF-Token": login.json()["csrf_token"]})
    assert playback.status_code == 200
    cookie = client.cookies.get("watchcove_session")
    assert cookie
    url = (f"https://localhost/api/videos/{media['video_id']}/stream"
           f"?playback_id={playback.json()['id']}")
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-tls_verify", "0",
                             "-headers", f"Cookie: watchcove_session={cookie}\r\n", "-ss", "1",
                             "-i", url, "-frames:v", "1", "-f", "null", "-"],
                            capture_output=True, timeout=30)
    assert result.returncode == 0, "Media decoder could not seek through HTTPS"
    print("PASS media decoder sought to one second through authenticated HTTPS")
