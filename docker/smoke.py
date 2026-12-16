"""Exercise the local HTTPS Compose stack through public routes only."""

import re
import subprocess
import sys
from pathlib import Path

import httpx


COMPOSE = ["docker", "compose", "-f", "compose.yaml", "-f", "docker/compose.smoke.yaml",
           "--env-file", ".local-smoke/compose.env"]
PASSWORD = "smoke-test-password-123"


def check(response, status):
    assert response.status_code == status, (response.request.url.path, response.status_code)
    return response


def verify(client, email, username):
    check(client.post("/api/auth/register", json={"email": email, "username": username,
                                                   "password": PASSWORD}), 202)
    output = subprocess.check_output([*COMPOSE, "logs", "app", "--no-color"], text=True)
    links = re.findall(r"email_verification for " + re.escape(email)
                       + r": https://localhost/verify-email#token=([^\s]+)", output)
    assert links, f"No verification email for {email}"
    check(client.post("/api/auth/verify-email", json={"token": links[-1]}), 204)


def main(video):
    with httpx.Client(base_url="https://localhost", verify=False, timeout=30) as first, \
         httpx.Client(base_url="https://localhost", verify=False, timeout=30) as second:
        assert "WatchCove" in check(first.get("/"), 200).text
        check(first.get("/library"), 200)
        check(first.get("/api/auth/me"), 401)
        check(first.get("/api/videos"), 401)
        denied = check(first.post("/api/auth/register", json={"email": "denied@example.org",
            "username": "denied", "password": PASSWORD}), 202)
        assert "email_verification for denied@example.org" not in subprocess.check_output(
            [*COMPOSE, "logs", "app", "--no-color"], text=True)
        verify(first, "approved@example.org", "approved")
        assert denied.json().get("detail")
        verify(second, "second@example.org", "second")
        assert denied.json() == check(first.post("/api/auth/register", json={"email":
            "denied@example.org", "username": "denied", "password": PASSWORD}), 202).json()
        check(first.post("/api/auth/login", json={"email": "denied@example.org",
            "password": PASSWORD}), 401)
        first_login = check(first.post("/api/auth/login", json={"email": "approved@example.org",
            "password": PASSWORD}), 200).json()
        second_login = check(second.post("/api/auth/login", json={"email": "second@example.org",
            "password": PASSWORD}), 200).json()
        assert first_login["csrf_token"] and second_login["csrf_token"]
        headers = {"X-CSRF-Token": first_login["csrf_token"]}
        with video.open("rb") as handle:
            uploaded = check(first.post("/api/upload", files={"file": ("sample.mp4", handle, "video/mp4")},
                                        headers=headers), 201).json()
        video_id = uploaded["video_id"]
        assert any(item["video_id"] == video_id for item in check(first.get("/api/videos"), 200).json())
        assert not any(item["video_id"] == video_id for item in check(second.get("/api/videos"), 200).json())
        lease = check(first.post("/api/playback", json={"video_id": video_id}, headers=headers), 200).json()["id"]
        url = f"/api/videos/{video_id}/stream?playback_id={lease}"
        partial = check(first.get(url, headers={"Range": "bytes=0-99"}), 206)
        assert partial.headers["Content-Range"].startswith("bytes 0-99/")
        assert len(partial.content) == 100
        check(first.get(url, headers={"Range": "bytes=999999999-"}), 416)
        check(second.get(url, headers={"Range": "bytes=0-99"}), 404)
        check(second.post("/api/playback", json={"video_id": video_id},
                          headers={"X-CSRF-Token": second_login["csrf_token"]}), 404)
        print("PASS public HTTPS, SPA, registration, login, upload, authorization and byte ranges")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
