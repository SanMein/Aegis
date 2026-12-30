from __future__ import annotations

import logging

import discord
from discord import app_commands

from .config import (
    ADMIN_ROLE_IDS,
    LOG_CHANNEL_ID,
    REVIEW_PANEL_CHANNEL_ID,
    SEND_CHANNEL_ID,
)
from .database import database
from .services import close_ticket, is_admin
from .ui import build_v2_view
from .views import (
    MainTicketPanelLayoutView,
    ReviewPanelLayoutView,
    send_delete_confirmation,
)

logger = logging.getLogger("verna.commands")


class TicketCommands(app_commands.Group):
    def __init__(self) -> None:
        super().__init__(name="c", description="Управление системой обращений Verna")

    async def _resolve_text_channel(
        self,
        interaction: discord.Interaction,
        channel_id: int,
    ) -> discord.TextChannel | None:
        channel = interaction.client.get_channel(channel_id)
        if isinstance(channel, discord.TextChannel):
            return channel
        try:
            channel = await interaction.client.fetch_channel(channel_id)
        except discord.HTTPException:
            return None
        return channel if isinstance(channel, discord.TextChannel) else None

    @app_commands.command(name="send", description="Опубликовать панель обращений")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def send_panel(self, interaction: discord.Interaction) -> None:
        target = await self._resolve_text_channel(interaction, SEND_CHANNEL_ID)
        if target is None:
            target = interaction.channel if isinstance(interaction.channel, discord.TextChannel) else None
        if target is None:
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель не опубликована",
                    "Не удалось определить текстовый канал. Проверьте SEND_CHANNEL_ID и права Verna.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        try:
            await target.send(
                view=MainTicketPanelLayoutView(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель не опубликована",
                    "У Verna нет прав на отправку сообщений в выбранный канал.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception("Не удалось опубликовать панель обращений")
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель не опубликована",
                    "Discord отклонил сообщение. Проверьте права бота и повторите попытку.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            view=build_v2_view("Панель опубликована", f"Канал: {target.mention}."),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        logger.info("Панель Verna опубликована пользователем %s", interaction.user.id)

    @app_commands.command(name="review", description="Опубликовать панель анонимных рецензий")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def send_review_panel(self, interaction: discord.Interaction) -> None:
        target = await self._resolve_text_channel(interaction, REVIEW_PANEL_CHANNEL_ID)
        if target is None:
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель рецензий не опубликована",
                    "Канал для панели рецензий не найден. Проверьте REVIEW_PANEL_CHANNEL_ID.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        try:
            await target.send(
                view=ReviewPanelLayoutView(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель рецензий не опубликована",
                    "У Verna нет прав на отправку сообщений в выбранный канал.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception("Не удалось опубликовать панель рецензий")
            await interaction.response.send_message(
                view=build_v2_view(
                    "Панель рецензий не опубликована",
                    "Discord отклонил сообщение. Проверьте права Verna и повторите попытку.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            view=build_v2_view("Панель рецензий опубликована", f"Канал: {target.mention}."),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="clear", description="Сбросить месячный счётчик обращений")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def clear_counter(self, interaction: discord.Interaction) -> None:
        previous = await database.reset_monthly_count()
        await interaction.response.send_message(
            view=build_v2_view(
                "Месячный счётчик сброшен",
                f"Предыдущее значение: {previous}. Реестр обращений сохранён.",
            ),
            ephemeral=True,
        )
        log_channel = await self._resolve_text_channel(interaction, LOG_CHANNEL_ID)
        if log_channel is not None:
            try:
                await log_channel.send(
                    view=build_v2_view(
                        "Сброс месячного счётчика",
                        f"Операцию выполнил пользователь <@{interaction.user.id}>.\nПредыдущее значение: {previous}.",
                    ),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                logger.exception("Не удалось отправить запись о сбросе счётчика")

    @app_commands.command(name="close", description="Закрыть текущее обращение")
    async def close_ticket_command(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                view=build_v2_view("Закрытие обращения", "Команда доступна только в канале обращения."),
                ephemeral=True,
            )
            return
        ticket = await database.get_ticket(interaction.channel.id)
        if ticket is None:
            await interaction.response.send_message(
                view=build_v2_view("Обращение не найдено", "Этот канал не зарегистрирован как обращение."),
                ephemeral=True,
            )
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message(
                view=build_v2_view("Недостаточно прав", "Закрыть обращение может его автор или администратор."),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await close_ticket(interaction, ticket)

    @app_commands.command(name="delete", description="Удалить текущее обращение")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def delete_ticket_command(self, interaction: discord.Interaction) -> None:
        await send_delete_confirmation(interaction)

    @app_commands.command(name="stats", description="Показать статистику обращений")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def ticket_statistics(self, interaction: discord.Interaction) -> None:
        opened, closed, total, monthly = await database.statistics()
        await interaction.response.send_message(
            view=build_v2_view(
                "Статистика Verna",
                f"**Открытые обращения:** {opened}\n"
                f"**Закрытые обращения:** {closed}\n"
                f"**Всего записей:** {total}\n"
                f"**Создано в текущем месяце:** {monthly}",
            ),
            ephemeral=True,
        )
