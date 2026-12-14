from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiohttp import web

from bot.crm_notifications import SupplierResponseNotifications
from bot.crm_products import crm_product_flag_text
from config import Config
from database.migrations import DatabaseMigrations
from database.schema import DatabaseSchema


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("admin_ids", "event_count", "send_results", "chat_ids", "expected_results"),
    [
        pytest.param(
            [1, 2, 1], 1,
            [None, TelegramNetworkError(method=None, message="offline"), None],
            [1, 2, 2], [{"retryAfterSeconds": 60}, {}, {}],
            id="retry-only-pending-after-restart",
        ),
        pytest.param(
            [1, 2], 2,
            [TelegramForbiddenError(method=None, message="bot was blocked"), None, None],
            [1, 2, 2], [{}, {}],
            id="forbidden-chat-does-not-keep-batch-pending",
        ),
        pytest.param(
            [1, 2, 3], 1,
            [
                None,
                TelegramForbiddenError(method=None, message="bot was blocked"),
                TelegramNetworkError(method=None, message="offline"),
                TelegramForbiddenError(method=None, message="bot was blocked"),
                None,
            ],
            [1, 2, 3, 2, 3], [{"retryAfterSeconds": 60}, {}],
            id="retry-temporary-error-even-with-forbidden-chat",
        ),
        pytest.param(
            [1], 1,
            [TelegramForbiddenError(method=None, message="bot was blocked"), None],
            [1, 1], [{"retryAfterSeconds": 3600}, {}],
            id="retry-later-if-nobody-received-the-message",
        ),
    ],
)
async def test_crm_notification_delivery(tmp_path, admin_ids, event_count, send_results, chat_ids, expected_results):
    db_path = tmp_path / "test.db"
    await DatabaseSchema.init_db(db_path)
    await DatabaseMigrations(db_path).run_migrations()

    event = {
        "id": "event-test-0",
        "supplierName": "Крепёж <Люкс>",
        "orderNumber": "1042",
        "orderUrl": "https://crm.example.test/orders/42",
        "counts": {"price": 1, "quantity": 0, "unavailable": 0, "replacement": 0},
        "priceChanges": [{"name": "Хомут", "from": "80.00", "to": "95.00"}],
    }
    results = []

    async def pending(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        return web.json_response({"notifications": [{**event, "id": f"event-test-{i}"} for i in range(event_count)]})

    async def result(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        results.append(await request.json())
        return web.Response(status=204)

    app = web.Application()
    app.router.add_get("/supplier-responses", pending)
    app.router.add_post("/supplier-responses/{event_id}/result", result)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"
    send = AsyncMock(side_effect=send_results)
    bot = SimpleNamespace(send_message=send)
    try:
        for _ in range(len(expected_results) // event_count):
            await SupplierResponseNotifications(bot, db_path, url, "test-token", admin_ids).poll()
        assert [call.kwargs["chat_id"] for call in send.await_args_list] == chat_ids
        assert results == expected_results
        message = send.await_args_list[0].kwargs
        assert "&lt;Люкс&gt;" in message["text"]
        assert "Хомут" in message["text"]
        assert not message["disable_notification"]
        assert message["reply_markup"].inline_keyboard[0][0].url == event["orderUrl"]
    finally:
        await runner.cleanup()


@pytest.mark.asyncio
async def test_product_flags_use_the_monitoring_sku_and_distinguish_ambiguous_links(monkeypatch):
    states = {
        "910000101": {"status": "matched", "dumpingConnected": True},
        "910000102": {"status": "matched", "dumpingConnected": False},
        "910000103": {"status": "ambiguous"},
        "910000104": {"status": "not_linked"},
    }

    async def flags(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        return web.json_response(states[request.match_info["sku"]])

    app = web.Application()
    app.router.add_get("/kaspi-products/{sku}/flags", flags)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    monkeypatch.setattr(Config, "CRM_NOTIFICATIONS_URL", f"http://127.0.0.1:{runner.addresses[0][1]}")
    monkeypatch.setattr(Config, "KASPIBOT_CRM_TOKEN", "test-token")
    try:
        assert "Демпинг подключён" in await crm_product_flag_text("910000101")
        assert await crm_product_flag_text("910000102") == ""
        assert "уточнить" in await crm_product_flag_text("910000103")
        assert "не найдена" in await crm_product_flag_text("910000104")
    finally:
        await runner.cleanup()
