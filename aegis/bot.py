from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .commands import TicketCommands
from .config import GUILD_ID, SYNC_COMMANDS
from .database import database
from .views import (
    ClosedTicketView,
    LegacyMainTicketView,
    LegacyTicketView,
    MainTicketView,
    TicketControlView,
)

logger = logging.getLogger("aegis.bot")


class AegisBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned_or("!"), intents=intents)
        self._guild_reconciled = False

    async def setup_hook(self) -> None:
        await database.initialize()
        self.add_view(MainTicketView())
        self.add_view(TicketControlView())
        self.add_view(ClosedTicketView())
        self.add_view(LegacyMainTicketView())
        self.add_view(LegacyTicketView())
        self.tree.add_command(TicketCommands())
        if SYNC_COMMANDS:
            synced = await self.tree.sync()
            logger.info("Синхронизировано slash-команд: %s", len(synced))


bot = AegisBot()


@bot.event
async def on_ready() -> None:
    logger.info("Бот %s подключён. Серверов: %s", bot.user, len(bot.guilds))
    if bot._guild_reconciled:
        return
    guild = bot.get_guild(GUILD_ID)
    if guild is None:
        logger.error("Сервер %s не найден. Проверьте GUILD_ID и доступ бота.", GUILD_ID)
        return
    if bot.user is None:
        return
    await database.reconcile_guild(guild, bot.user.id)
    bot._guild_reconciled = True
    logger.info("Проверка состояния тикетов завершена")


@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel) -> None:
    if not isinstance(channel, discord.TextChannel):
        return
    ticket = await database.get_ticket(channel.id)
    if ticket is not None and ticket["status"] != "deleted":
        await database.set_status(channel.id, "deleted")
        logger.info("Запись об удалённом канале %s обновлена", channel.id)


@bot.event
async def on_disconnect() -> None:
    logger.warning("Соединение с Discord потеряно")


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    original = getattr(error, "original", error)
    if isinstance(original, app_commands.MissingAnyRole):
        message = "Недостаточно прав для выполнения этой команды."
    elif isinstance(original, app_commands.CommandOnCooldown):
        message = "Команда временно недоступна. Повторите попытку позднее."
    else:
        message = "При выполнении команды произошла ошибка. Администрация уведомлена."
        logger.error(
            "Ошибка slash-команды",
            exc_info=(type(original), original, original.__traceback__),
        )
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        logger.exception("Не удалось отправить сообщение об ошибке")
