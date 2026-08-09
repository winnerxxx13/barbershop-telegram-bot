import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.handlers.admin import admin_menu


class AdminAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_regular_user_cannot_open_admin_menu(self) -> None:
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=100),
            answer=AsyncMock(),
        )

        await admin_menu(message, admin_id=999)

        message.answer.assert_awaited_once_with(
            "Команда доступна только администратору."
        )


if __name__ == "__main__":
    unittest.main()
