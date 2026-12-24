"""La rete dei test non `live` è chiusa anche ai client che non passano da `socket` (conftest)."""
import primp
import pytest


def test_the_http_client_of_ddgs_is_blocked():
    with pytest.raises(ConnectionRefusedError, match="Rete bloccata"):
        primp.Client()
