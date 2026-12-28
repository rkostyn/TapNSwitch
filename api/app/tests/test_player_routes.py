"""Players exist only inside an Event: there are no routes for Players on their own."""
import pytest

from app.tests.helpers import headers


@pytest.mark.parametrize("method,path", [
    ("GET", "/player"),
    ("POST", "/player"),
    ("GET", "/player/some-player-id"),
    ("DELETE", "/player/some-player-id"),
])
@pytest.mark.parametrize("signed_in", [True, False])
def test_there_are_no_player_routes_outside_an_event(client, auth_token, method, path, signed_in):
    body = {"player_name": "Alice"} if method == "POST" else None
    response = client.request(method, path, json=body, headers=headers(auth_token) if signed_in else {})
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
