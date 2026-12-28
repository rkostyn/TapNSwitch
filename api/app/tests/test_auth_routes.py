import base64

from app.models.auth import LoginRequest


def test_login(client):
    credentials = "testuser:testpassword"
    encoded = base64.b64encode(credentials.encode()).decode()
    response = client.post("/auth/login", json=LoginRequest(credentials=encoded).model_dump())
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 604800


def test_refresh_token(client):
    credentials = "testuser:testpassword"
    encoded = base64.b64encode(credentials.encode()).decode()
    old_token = client.post("/auth/login", json={"credentials": encoded}).json()["access_token"]

    response = client.post("/auth/refresh", headers={"Authorization": f"Bearer {old_token}"})
    assert response.status_code == 200
    data = response.json()
    assert data["expires_in"] == 604800
    new_token = data["access_token"]
    assert new_token != old_token

    # The new token authenticates, and the old one still does for its last minute
    assert client.get("/auth/user", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    assert client.get("/auth/user", headers={"Authorization": f"Bearer {old_token}"}).status_code == 200


def test_refresh_invalid_token(client):
    response = client.post("/auth/refresh", headers={"Authorization": "Bearer bogus-token"})
    assert response.status_code == 401


def test_refresh_unauthenticated(client):
    response = client.post("/auth/refresh")
    assert response.status_code in (401, 403)


def test_login_invalid_credentials(client):
    credentials = "testuser:wrongpassword"
    encoded = base64.b64encode(credentials.encode()).decode()
    response = client.post("/auth/login", json={"credentials": encoded})
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"


def test_login_malformed_base64(client):
    response = client.post("/auth/login", json={"credentials": "not-valid-base64!!!"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid base64 credentials"


def test_login_missing_separator(client):
    encoded = base64.b64encode(b"nocolon").decode()
    response = client.post("/auth/login", json={"credentials": encoded})
    assert response.status_code == 400
    assert response.json()["detail"] == "Credentials must be user:pass"


def test_get_authenticated_user(client):
    credentials = base64.b64encode(b"testuser:testpassword").decode()
    token = client.post("/auth/login", json={"credentials": credentials}).json()["access_token"]
    response = client.get("/auth/user", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    data = response.json()
    assert data["user_name"] == "testuser"
    assert data["email"] == "test-user@yeetbox.net"


def test_get_user_unauthenticated(client):
    response = client.get("/auth/user", headers={"Authorization": "Bearer invalidtoken"})
    assert response.status_code == 401


async def test_login_rate_limit(client, redis_client):
    key = "rate_limit:/auth/login:testclient"
    try:
        await redis_client.delete(key)
        for _ in range(10):
            await redis_client.incr(key)
        credentials = base64.b64encode(b"testuser:wrongpassword").decode()
        response = client.post("/auth/login", json={"credentials": credentials})
        assert response.status_code == 429
    finally:
        await redis_client.delete(key)


async def test_register_rate_limit(client, redis_client):
    key = "rate_limit:/auth/register:testclient"
    try:
        await redis_client.delete(key)
        for _ in range(5):
            await redis_client.incr(key)
        response = client.post("/auth/register", json={
            "username": "ratelimituser",
            "password": "somepassword123",
            "email": "rl@example.com",
            "invite": "any",
        })
        assert response.status_code == 429
    finally:
        await redis_client.delete(key)


def test_logout(client):
    credentials = base64.b64encode(b"testuser:testpassword").decode()
    token = client.post("/auth/login", json={"credentials": credentials}).json()["access_token"]
    response = client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["message"] == "ok"


def test_logout_unauthenticated(client):
    response = client.post("/auth/logout")
    assert response.status_code == 401


def test_logout_invalidates_token(client):
    credentials = base64.b64encode(b"testuser:testpassword").decode()
    token = client.post("/auth/login", json={"credentials": credentials}).json()["access_token"]
    client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    # Token should no longer work for protected endpoints
    response = client.get("/auth/user", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
