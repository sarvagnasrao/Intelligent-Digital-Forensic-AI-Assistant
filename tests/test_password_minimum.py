"""First-run setup and User Management ask for the same password length."""
from app.auth import service
from app.ui.pages import user_management_page


def test_one_minimum_of_twelve():
    assert service.MIN_PASSWORD_LENGTH == 12
    assert user_management_page.MIN_PASSWORD_LENGTH == 12
