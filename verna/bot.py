from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .commands import TicketCommands
from .config import APP_NAME, GUILD_ID, SYNC_COMMANDS, VERSION
from .database import database
from .views import (
    ClosedTicketLayoutView,
    LegacyPanelView,
    LegacyTicketView,
    MainTicketPanelLayoutView,
    ReviewPanelLayoutView,
    TicketControlLayoutView,
)

logger = logging.getLogger("verna.bot")


class VernaBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(command_prefix=commands.when_mentioned_or("!"), intents=intents)
        self._guild_reconciled = False

    async def setup_hook(self) -> None:
        await database.initialize()
        self.add_view(MainTicketPanelLayoutView())
        self.add_view(ReviewPanelLayoutView())
        self.add_view(TicketControlLayoutView())
        self.add_view(ClosedTicketLayoutView())
        self.add_view(LegacyPanelView())
        self.add_view(LegacyTicketView())
        self.tree.add_command(TicketCommands())
        if SYNC_COMMANDS:
            synced = await self.tree.sync()
            logger.info("Синхронизировано slash-команд: %s", len(synced))

    async def on_ready(self) -> None:
        logger.info(
            "%s v%s подключена как %s. Серверов: %s",
            APP_NAME,
            VERSION,
            self.user,
            len(self.guilds),
        )
        if self.user is None:
            return
        try:
            await self.change_presence(
                status=discord.Status.online,
                activity=discord.Activity(
                    type=discord.ActivityType.watching,
                    name=f"{APP_NAME} · v{VERSION}",
                ),
            )
        except discord.HTTPException:
            logger.exception("Не удалось установить статус Verna")
        if self._guild_reconciled:
            return
        guild = self.get_guild(GUILD_ID)
        if guild is None:
            logger.error("Сервер %s не найден. Проверьте GUILD_ID и доступ бота.", GUILD_ID)
            return
        await database.reconcile_guild(guild, self.user.id)
        self._guild_reconciled = True
        logger.info("Проверка состояния обращений завершена")

    async def on_disconnect(self) -> None:
        logger.warning("Соединение с Discord потеряно")


bot = VernaBot()


@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel) -> None:
    if not isinstance(channel, discord.TextChannel):
        return
    ticket = await database.get_ticket(channel.id)
    if ticket is not None and ticket["status"] != "deleted":
        await database.set_status(channel.id, "deleted")
        logger.info("Запись об удалённом обращении %s обновлена", channel.id)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    from .ui import build_v2_view

    original = getattr(error, "original", error)
    if isinstance(original, app_commands.MissingAnyRole):
        title = "Недостаточно прав"
        message = "У вас нет роли, необходимой для выполнения этой команды."
    elif isinstance(original, app_commands.MissingPermissions):
        title = "Недостаточно прав"
        message = "У вас отсутствует разрешение, необходимое для выполнения этой команды."
    elif isinstance(original, app_commands.CommandOnCooldown):
        title = "Команда временно недоступна"
        message = "Повторите попытку позднее."
    else:
        title = "Ошибка выполнения команды"
        message = "При выполнении команды произошла ошибка. Администрация уведомлена."
        logger.error(
            "Ошибка slash-команды Verna",
            exc_info=(type(original), original, original.__traceback__),
        )
    view = build_v2_view(title, message, accent_color=0xC0392B)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)
    except discord.HTTPException:
        logger.exception("Не удалось отправить сообщение об ошибке")
