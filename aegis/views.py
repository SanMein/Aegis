from __future__ import annotations

import logging

import discord

from .config import FOOTER_TEXT, MSF_ROLE_ID, TICKET_TYPES
from .database import database
from .services import close_ticket, is_admin, send_transcript, create_ticket

logger = logging.getLogger("aegis.views")


class TicketSubmissionModal(discord.ui.Modal):
    def __init__(self, ticket_type: str):
        ticket_data = TICKET_TYPES[ticket_type]
        super().__init__(title=f"Форма: {ticket_data.title}", timeout=900)
        self.ticket_type = ticket_type
        hints = {
            "admin_complaint": (
                "Укажите должностное лицо и его должность",
                "Опишите нарушение, время, место, участников и последствия",
                "Ссылки на доказательства, переписку и документы",
            ),
            "op_complaint": (
                "Укажите оперативника, позывной или Discord ID",
                "Опишите событие, время, место, свидетелей и последствия",
                "Ссылки на записи, сообщения и иные подтверждения",
            ),
            "application": (
                "Укажите подразделение, формирование или предмет заявления",
                "Опишите требуемое решение, перевод, должность или изменение",
                "Ссылки на положения, документы и обоснование целесообразности",
            ),
            "suggestion": (
                "Укажите область: структура, документы, Discord, техника и другое",
                "Опишите проблему, предлагаемое решение и ожидаемый результат",
                "Примеры, ссылки, расчёты и материалы в поддержку предложения",
            ),
            "registration": (
                "Укажите позывной, игровой никнейм или регистрационные данные",
                "Укажите выбранный корпус и желаемое формирование",
                "При необходимости добавьте ссылку на профиль или материалы",
            ),
            "diplomacy": (
                "Укажите организацию, её тип и официальное наименование",
                "Опишите представителя, численность, цель и условия взаимодействия",
                "Контактные данные, документы и проект соглашения",
            ),
        }[ticket_type]
        self.callsign = discord.ui.TextInput(
            label="Позывной / наименование",
            placeholder="Ваш позывной или официальное наименование организации",
            min_length=2,
            max_length=80,
            required=True,
        )
        self.position = discord.ui.TextInput(
            label="Должность / статус",
            placeholder="Должность, корпус, грейд или статус представителя",
            max_length=120,
            required=False,
        )
        self.subject = discord.ui.TextInput(
            label="Объект обращения",
            placeholder=hints[0],
            max_length=120,
            required=False,
        )
        self.details = discord.ui.TextInput(
            label="Суть обращения",
            placeholder=hints[1],
            style=discord.TextStyle.paragraph,
            min_length=10,
            max_length=1000,
            required=True,
        )
        self.evidence = discord.ui.TextInput(
            label="Обоснование / доказательства / ссылки",
            placeholder=hints[2],
            style=discord.TextStyle.paragraph,
            max_length=1000,
            required=False,
        )
        for field in (self.callsign, self.position, self.subject, self.details, self.evidence):
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        submitted = {
            "callsign": self.callsign.value.strip(),
            "position": self.position.value.strip() or "Не указано",
            "subject": self.subject.value.strip() or "Не указано",
            "details": self.details.value.strip(),
            "evidence": self.evidence.value.strip() or "Не приложено",
        }
        await create_ticket(interaction, self.ticket_type, submitted)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(
            "Ошибка обработки формы",
            exc_info=(type(error), error, error.__traceback__),
        )
        message = "Не удалось обработать форму. Повторите отправку или обратитесь к администрации."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class MainTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="А. Жалоба", emoji="🛡️", style=discord.ButtonStyle.danger, custom_id="aegis:open:admin_complaint")
    async def admin_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("admin_complaint"))

    @discord.ui.button(label="О. Жалоба", emoji="👤", style=discord.ButtonStyle.primary, custom_id="aegis:open:op_complaint")
    async def op_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("op_complaint"))

    @discord.ui.button(label="Заявление", emoji="📑", style=discord.ButtonStyle.success, custom_id="aegis:open:application")
    async def application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("application"))

    @discord.ui.button(label="Идея", emoji="💡", style=discord.ButtonStyle.success, custom_id="aegis:open:suggestion")
    async def suggestion(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("suggestion"))

    @discord.ui.button(label="Регистрация", emoji="📝", style=discord.ButtonStyle.primary, custom_id="aegis:open:registration")
    async def registration(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("registration"))

    @discord.ui.button(label="Дипломатия", emoji="🤝", style=discord.ButtonStyle.secondary, custom_id="aegis:open:diplomacy")
    async def diplomacy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("diplomacy"))


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Закрыть тикет", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="aegis:ticket:close")
    async def close_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
        if ticket is None:
            await interaction.response.send_message("Этот канал не зарегистрирован как тикет.", ephemeral=True)
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message("Закрыть тикет может его автор или администратор.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await close_ticket(interaction, ticket)

    @discord.ui.button(label="Логирование", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="aegis:ticket:log")
    async def log_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Недостаточно прав для получения лога.", ephemeral=True)
            return
        await send_transcript(interaction)

    @discord.ui.button(label="Удалить тикет", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="aegis:ticket:delete")
    async def delete_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Удалять тикеты могут только администраторы.", ephemeral=True)
            return
        await send_delete_confirmation(interaction)


class ClosedTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Открыть тикет", emoji="🔓", style=discord.ButtonStyle.success, custom_id="aegis:ticket:reopen")
    async def reopen_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
        if ticket is None:
            await interaction.response.send_message("Этот канал не зарегистрирован как тикет.", ephemeral=True)
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message("Повторно открыть тикет может его автор или администратор.", ephemeral=True)
            return
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or guild is None:
            await interaction.response.send_message("Не удалось определить канал тикета.", ephemeral=True)
            return
        owner = guild.get_member(int(ticket["user_id"]))
        if owner is None:
            try:
                owner = await guild.fetch_member(int(ticket["user_id"]))
            except discord.HTTPException:
                owner = None
        if owner is not None:
            await channel.set_permissions(
                owner,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )
        if ticket["ticket_type"] == "suggestion":
            role = guild.get_role(MSF_ROLE_ID)
            if role is not None:
                await channel.set_permissions(role, overwrite=None)
        await database.set_status(channel.id, "open")
        embed = discord.Embed(
            title="Тикет открыт",
            description="Обращение вновь доступно для обсуждения. Используйте кнопку закрытия после завершения работы.",
            color=0x32965A,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.edit_message(embed=embed, view=TicketControlView())

    @discord.ui.button(label="Логирование", emoji="📋", style=discord.ButtonStyle.secondary, custom_id="aegis:ticket:closed:log")
    async def log_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Недостаточно прав для получения лога.", ephemeral=True)
            return
        await send_transcript(interaction)

    @discord.ui.button(label="Удалить тикет", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="aegis:ticket:closed:delete")
    async def delete_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Удалять тикеты могут только администраторы.", ephemeral=True)
            return
        await send_delete_confirmation(interaction)


class DeleteConfirmationView(discord.ui.View):
    def __init__(self, channel_id: int):
        super().__init__(timeout=60)
        self.channel_id = channel_id
        self.message: discord.InteractionMessage | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Подтвердить удаление может только администратор.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="Подтвердить удаление", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="aegis:delete:confirm")
    async def confirm_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        channel = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.edit_message(content="Канал уже удалён или недоступен.", embed=None, view=None)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await channel.delete(reason=f"Удаление тикета администратором {interaction.user}")
        except discord.HTTPException:
            logger.exception("Не удалось удалить тикет %s", self.channel_id)
            await interaction.edit_original_response(
                content="Не удалось удалить канал. Проверьте права бота и повторите попытку.",
                embed=None,
                view=None,
            )
            return
        await database.set_status(self.channel_id, "deleted")
        await interaction.edit_original_response(content="Тикет удалён.", embed=None, view=None)
        logger.info("Тикет %s удалён пользователем %s", self.channel_id, interaction.user)
        self.stop()

    @discord.ui.button(label="Отменить", emoji="✖️", style=discord.ButtonStyle.secondary, custom_id="aegis:delete:cancel")
    async def cancel_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        await interaction.response.edit_message(content="Удаление отменено.", embed=None, view=self)
        self.stop()


async def send_delete_confirmation(interaction: discord.Interaction) -> None:
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("Команда доступна только в текстовом канале тикета.", ephemeral=True)
        return
    ticket = await database.get_ticket(interaction.channel.id)
    if ticket is None or ticket["status"] == "deleted":
        await interaction.response.send_message("Канал не зарегистрирован как активный тикет.", ephemeral=True)
        return
    view = DeleteConfirmationView(interaction.channel.id)
    embed = discord.Embed(
        title="Подтверждение удаления",
        description="Канал будет удалён без возможности восстановления. Подтвердите действие в течение 60 секунд.",
        color=0xC0392B,
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException:
        view.message = None


class LegacyMainTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="А.Жалоба", style=discord.ButtonStyle.danger, custom_id="btn_admin_complaint")
    async def admin_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("admin_complaint"))

    @discord.ui.button(label="О.Жалоба", style=discord.ButtonStyle.primary, custom_id="btn_op_complaint")
    async def op_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("op_complaint"))

    @discord.ui.button(label="Заявление", style=discord.ButtonStyle.success, custom_id="btn_application")
    async def application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("application"))

    @discord.ui.button(label="Идея", style=discord.ButtonStyle.success, custom_id="btn_suggestion")
    async def suggestion(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("suggestion"))

    @discord.ui.button(label="Регистрация", style=discord.ButtonStyle.primary, custom_id="btn_registration")
    async def registration(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("registration"))

    @discord.ui.button(label="Дипломатия", style=discord.ButtonStyle.secondary, custom_id="btn_diplomacy")
    async def diplomacy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketSubmissionModal("diplomacy"))


class LegacyTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Закрыть тикет", style=discord.ButtonStyle.danger, custom_id="btn_close_ticket")
    async def close_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
        if ticket is None:
            await interaction.response.send_message("Этот канал не зарегистрирован как тикет.", ephemeral=True)
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message("Закрыть тикет может его автор или администратор.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await close_ticket(interaction, ticket)

    @discord.ui.button(label="Открыть тикет", style=discord.ButtonStyle.success, custom_id="btn_reopen_ticket")
    async def reopen_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
        if ticket is None:
            await interaction.response.send_message("Этот канал не зарегистрирован как тикет.", ephemeral=True)
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message("Открыть тикет может его автор или администратор.", ephemeral=True)
            return
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or guild is None:
            await interaction.response.send_message("Не удалось определить канал тикета.", ephemeral=True)
            return
        owner = guild.get_member(int(ticket["user_id"]))
        if owner is None:
            try:
                owner = await guild.fetch_member(int(ticket["user_id"]))
            except discord.HTTPException:
                owner = None
        if owner is not None:
            await channel.set_permissions(
                owner,
                view_channel=True,
                send_messages=True,
                read_message_history=True,
            )
        if ticket["ticket_type"] == "suggestion":
            role = guild.get_role(MSF_ROLE_ID)
            if role is not None:
                await channel.set_permissions(role, overwrite=None)
        await database.set_status(channel.id, "open")
        embed = discord.Embed(
            title="Тикет открыт",
            description="Обращение вновь доступно для обсуждения.",
            color=0x32965A,
        )
        embed.set_footer(text=FOOTER_TEXT)
        await interaction.response.edit_message(embed=embed, view=TicketControlView())

    @discord.ui.button(label="Логирование", style=discord.ButtonStyle.secondary, custom_id="btn_log_ticket")
    async def log_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Недостаточно прав для получения лога.", ephemeral=True)
            return
        await send_transcript(interaction)

    @discord.ui.button(label="Удалить тикет", style=discord.ButtonStyle.danger, custom_id="btn_delete_ticket")
    async def delete_ticket_button(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message("Удалять тикеты могут только администраторы.", ephemeral=True)
            return
        await send_delete_confirmation(interaction)
