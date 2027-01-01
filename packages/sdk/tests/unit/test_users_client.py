import httpx
import pytest

from projectdavid.clients.users_client import UsersClient


def client(*answer, **more):
    """A client whose server gives this one answer."""
    transport = httpx.MockTransport(lambda request: httpx.Response(*answer, **more))
    users = UsersClient(base_url="http://core", api_key="ea_test")
    users.client = httpx.Client(base_url="http://core", transport=transport)
    return users


def test_an_erased_user_is_confirmed_by_an_answer_without_a_body():
    assert client(204).delete_user("user_1").success is True


def test_what_an_answer_says_of_the_erasure_is_handed_on():
    said = {"success": True, "message": "accepted"}
    assert client(200, json=said).delete_user("user_1").message == "accepted"


def test_a_refused_erasure_is_an_error():
    with pytest.raises(httpx.HTTPStatusError):
        client(409, json={"detail": "pending"}).delete_user("user_1")
