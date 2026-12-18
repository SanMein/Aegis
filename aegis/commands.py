from __future__ import annotations

import logging

import discord
from discord import app_commands

from .config import ADMIN_ROLE_IDS, FOOTER_TEXT, LOG_CHANNEL_ID, SEND_CHANNEL_ID
from .database import database
from .services import close_ticket, is_admin
from .views import MainTicketView, send_delete_confirmation

logger = logging.getLogger("aegis.commands")


class TicketCommands(app_commands.Group):
    def __init__(self):
        super().__init__(name="c", description="Управление системой обращений Aegis")

    @app_commands.command(name="send", description="Опубликовать панель обращений")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def send_panel(self, interaction: discord.Interaction) -> None:
        client = interaction.client
        target = client.get_channel(SEND_CHANNEL_ID) if SEND_CHANNEL_ID else None
        if not isinstance(target, discord.TextChannel):
            target = interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("Не удалось определить текстовый канал для панели.", ephemeral=True)
            return
        embed = discord.Embed(
            title="СИСТЕМА ОБРАЩЕНИЙ ЧВК «MSF-043»",
            description=(
                "Выберите категорию обращения. После выбора откроется единая интерактивная форма. "
                "Заполненные сведения будут автоматически сохранены в приватном канале обращения.\n\n"
                "**Категории:**\n"
                "🛡️ Административная жалоба — обращения на должностных лиц.\n"
                "👤 Оперативная жалоба — обращения на оперативный состав.\n"
                "📑 Заявление — кадровые и организационные вопросы.\n"
                "💡 Идея — предложения по развитию Компании.\n"
                "📝 Регистрация — первичная регистрация участника.\n"
                "🤝 Дипломатия — обращения внешних организаций.\n\n"
                "**Порядок подачи:** выберите категорию, заполните все обязательные поля и отправьте форму. "
                "Дополнительные материалы и ссылки указывайте в соответствующем поле."
            ),
            color=0x252A34,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await target.send(embed=embed, view=MainTicketView())
        await interaction.response.send_message(f"Панель опубликована в {target.mention}.", ephemeral=True)
        logger.info("Панель обращений опубликована пользователем %s", interaction.user)

    @app_commands.command(name="clear", description="Сбросить месячный счётчик обращений")
    @app_commands.checks.has_any_role(*ADMIN_ROLE_IDS)
    async def clear_counter(self, interaction: discord.Interaction) -> None:
        previous = await database.reset_monthly_count()
        await interaction.response.send_message(
            f"Месячный счётчик сброшен. Предыдущее значение: {previous}. Реестр обращений сохранён.",
            ephemeral=True,
        )
        log_channel = interaction.client.get_channel(LOG_CHANNEL_ID)
        if isinstance(log_channel, discord.TextChannel):
            try:
                await log_channel.send(
                    f"Месячный счётчик обращений сброшен пользователем {interaction.user.mention}. Было: {previous}.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                logger.exception("Не удалось отправить запись о сбросе счётчика")

    @app_commands.command(name="close", description="Закрыть текущее обращение")
    async def close_ticket_command(self, interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message("Команда доступна только в канале обращения.", ephemeral=True)
            return
        ticket = await database.get_ticket(interaction.channel.id)
        if ticket is None:
            await interaction.response.send_message("Этот канал не зарегистрирован как обращение.", ephemeral=True)
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message("Закрыть обращение может его автор или администратор.", ephemeral=True)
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
        embed = discord.Embed(title="Статистика Aegis", color=0x5865F2)
        embed.add_field(name="Открытые обращения", value=str(opened), inline=True)
        embed.add_field(name="Закрытые обращения", value=str(closed), inline=True)
        embed.add_field(name="Всего записей", value=str(total), inline=True)
        embed.add_field(name="Создано в текущем месяце", value=str(monthly), inline=False)
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.send_message(embed=embed, ephemeral=True)
