from __future__ import annotations

import asyncio
import logging
import os

import discord

from aegis.bot import bot
from aegis.database import database

logger = logging.getLogger("aegis")


async def main() -> None:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Переменная BOT_TOKEN не задана. Создайте .env на основе .env.example.")
    logger.info("Запуск Aegis")
    try:
        async with bot:
            await bot.start(token, reconnect=True)
    except discord.LoginFailure as exc:
        raise RuntimeError("Discord отклонил BOT_TOKEN. Проверьте токен в настройках приложения.") from exc
    finally:
        await database.close()
        logger.info("Aegis остановлен")


if __name__ == "__main__":
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Остановка по запросу пользователя")
    except Exception:
        logger.exception("Критическая ошибка запуска")
        raise
