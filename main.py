from __future__ import annotations

import asyncio
import logging
import os

import discord
from dotenv import load_dotenv

from verna.bot import bot
from verna.config import APP_NAME, VERSION
from verna.database import database

logger = logging.getLogger("verna")


async def main() -> None:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Переменная BOT_TOKEN не задана. Создайте .env на основе .env.example.")
    logger.info("Запуск %s v%s", APP_NAME, VERSION)
    try:
        async with bot:
            await bot.start(token, reconnect=True)
    except discord.LoginFailure as exc:
        raise RuntimeError("Discord отклонил BOT_TOKEN. Проверьте токен приложения.") from exc
    finally:
        await database.close()
        logger.info("%s остановлена", APP_NAME)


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
        logger.exception("Критическая ошибка запуска Verna")
        raise
