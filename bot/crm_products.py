"""Read the CRM status for a monitored Kaspi product."""
import asyncio
import logging
import re

import aiohttp

from config import Config

logger = logging.getLogger(__name__)


async def crm_product_flag_text(sku: str) -> str:
    if not Config.CRM_NOTIFICATIONS_URL or not Config.KASPIBOT_CRM_TOKEN or not re.fullmatch(r"[0-9]{1,20}", sku):
        return ""

    url = f"{Config.CRM_NOTIFICATIONS_URL.rstrip('/')}/kaspi-products/{sku}/flags"
    try:
        async with aiohttp.ClientSession(
            headers={"Authorization": f"Bearer {Config.KASPIBOT_CRM_TOKEN}"},
            timeout=aiohttp.ClientTimeout(total=3),
        ) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    logger.warning("CRM product flags returned HTTP %s for SKU %s", response.status, sku)
                    return "Статус демпинга в CRM недоступен.\n"
                data = await response.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
        logger.warning("Could not load CRM product flags for SKU %s: %s", sku, type(error).__name__)
        return "Статус демпинга в CRM недоступен.\n"

    if isinstance(data, dict):
        status = data.get("status")
        if status == "matched" and isinstance(data.get("dumpingConnected"), bool):
            return "🔴 <b>Демпинг подключён</b>\n" if data["dumpingConnected"] else ""
        if status == "ambiguous":
            return "Связь с карточкой CRM нужно уточнить.\n"
        if status == "not_linked":
            return "Карточка в CRM не найдена.\n"

    logger.warning("Unexpected CRM product flags payload for SKU %s", sku)
    return "Статус демпинга в CRM недоступен.\n"
