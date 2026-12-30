from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass, field

import discord

from .config import (
    GUILD_ID,
    MSF_ROLE_ID,
    REVIEW_SUBMISSION_CHANNEL_ID,
    TICKET_TYPES,
)
from .database import database
from .registration import (
    CORPS,
    EXTERNAL_SUBJECT_OPTIONS,
    FORMATIONS,
    generate_registration_codes,
    normalize_roblox_username,
    validate_callsign,
)
from .services import close_ticket, create_ticket, is_admin, send_transcript
from .ui import RoutedButton, RoutedSelect, build_v2_container, build_v2_view

logger = logging.getLogger("verna.views")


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
            "diplomacy": (
                "Укажите организацию, её тип и официальное наименование",
                "Опишите представителя, численность, цель и условия взаимодействия",
                "Контактные данные, документы и проект соглашения",
            ),
        }[ticket_type]
        self.callsign = discord.ui.TextInput(
            placeholder="Ваш позывной или официальное наименование",
            min_length=2,
            max_length=80,
            required=True,
        )
        self.position = discord.ui.TextInput(
            placeholder="Должность, корпус, грейд или статус представителя",
            max_length=120,
            required=False,
        )
        self.subject = discord.ui.TextInput(
            placeholder=hints[0],
            max_length=120,
            required=False,
        )
        self.details = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder=hints[1],
            min_length=10,
            max_length=1000,
            required=True,
        )
        self.evidence = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder=hints[2],
            max_length=1000,
            required=False,
        )
        self.add_item(discord.ui.Label(text="Позывной / наименование", component=self.callsign))
        self.add_item(discord.ui.Label(text="Должность / статус", component=self.position))
        self.add_item(discord.ui.Label(text="Объект обращения", component=self.subject))
        self.add_item(discord.ui.Label(text="Суть обращения", component=self.details))
        self.add_item(discord.ui.Label(text="Обоснование / доказательства / ссылки", component=self.evidence))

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
            "Ошибка обработки формы обращения",
            exc_info=(type(error), error, error.__traceback__),
        )
        view = build_v2_view(
            "Ошибка обработки формы",
            "Не удалось обработать сведения. Повторите отправку или обратитесь к администрации.",
            accent_color=0xC0392B,
        )
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)


class RegistrationChoiceSelect(RoutedSelect):
    def __init__(
        self,
        *,
        placeholder: str,
        options: list[discord.SelectOption],
        callback,
        min_values: int = 1,
    ):
        super().__init__(
            callback,
            placeholder=placeholder,
            min_values=min_values,
            max_values=1,
            options=options,
        )


class RegistrationSelectionLayout(discord.ui.LayoutView):
    def __init__(self, owner_id: int):
        super().__init__(timeout=900)
        self.owner_id = owner_id
        self.state: dict[str, str] = {
            "corps": "",
            "formation": "",
            "external_subject": "",
        }

        def changed(key: str):
            async def callback(interaction: discord.Interaction) -> None:
                values = interaction.data.get("values", []) if interaction.data else []
                self.state[key] = str(values[0]) if values else ""
                await interaction.response.edit_message(view=self)
            return callback

        corps_select = RegistrationChoiceSelect(
            placeholder="Выберите корпус",
            options=[discord.SelectOption(label=value, value=value) for value in CORPS],
            callback=changed("corps"),
        )
        formation_select = RegistrationChoiceSelect(
            placeholder="Выберите формирование (необязательно)",
            options=[discord.SelectOption(label=value, value=value) for value in FORMATIONS],
            callback=changed("formation"),
            min_values=0,
        )
        external_select = RegistrationChoiceSelect(
            placeholder="Укажите вступление в иной субъект",
            options=[discord.SelectOption(label=value, value=value) for value in EXTERNAL_SUBJECT_OPTIONS],
            callback=changed("external_subject"),
        )

        async def open_details(interaction: discord.Interaction) -> None:
            missing = []
            if not self.state["corps"]:
                missing.append("корпус")
            if not self.state["external_subject"]:
                missing.append("сведения о вступлении в иной субъект")
            if missing:
                await interaction.response.send_message(
                    view=build_v2_view(
                        "Не заполнены обязательные поля",
                        "Выберите: " + ", ".join(missing) + ".",
                        accent_color=0xC0392B,
                    ),
                    ephemeral=True,
                )
                return
            await interaction.response.send_modal(RegistrationDetailsModal(self.state.copy()))

        self.add_item(
            build_v2_container(
                "Регистрация участника",
                "Выберите корпус, плановое формирование и сведения о нахождении в штате иного субъекта. "
                "После выбора откройте форму для позывного, никнейма Roblox и комментария.",
                accent_color=0x4C83C3,
                rows=[
                    [corps_select],
                    [formation_select],
                    [external_select],
                    [
                        RoutedButton(
                            open_details,
                            label="Перейти к заполнению",
                            emoji="➡️",
                            style=discord.ButtonStyle.primary,
                            custom_id=f"verna:registration:continue:{uuid.uuid4().hex}",
                        )
                    ],
                ],
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                view=build_v2_view("Форма занята", "Эту регистрационную форму открыл другой участник."),
                ephemeral=True,
            )
            return False
        return True


class RegistrationDetailsModal(discord.ui.Modal):
    def __init__(self, choices: dict[str, str]):
        super().__init__(title="Регистрация · личные сведения", timeout=900)
        self.choices = choices
        self.callsign = discord.ui.TextInput(
            placeholder="От 2 до 10 символов кириллицей",
            min_length=2,
            max_length=10,
            required=True,
        )
        self.roblox_username = discord.ui.TextInput(
            placeholder="@RobloxUsername",
            min_length=3,
            max_length=21,
            required=True,
        )
        self.comment = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Дополнительные сведения, до 512 символов",
            max_length=512,
            required=False,
        )
        self.add_item(discord.ui.Label(text="Позывной", description="От 2 до 10 символов на русском языке.", component=self.callsign))
        self.add_item(discord.ui.Label(text="Никнейм Roblox", description="Укажите поисковой никнейм через «@».", component=self.roblox_username))
        self.add_item(discord.ui.Label(text="Комментарий", description="Необязательное поле, не более 512 символов.", component=self.comment))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        callsign = self.callsign.value.strip()
        roblox_username = normalize_roblox_username(self.roblox_username.value)
        if not validate_callsign(callsign):
            await interaction.response.send_message(
                view=build_v2_view(
                    "Некорректный позывной",
                    "Укажите от 2 до 10 символов кириллицей. Цифры, пробелы и латиница не допускаются.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return
        if roblox_username is None:
            await interaction.response.send_message(
                view=build_v2_view(
                    "Некорректный никнейм Roblox",
                    "Укажите от 3 до 20 символов: латинские буквы, цифры или знак подчёркивания. Символ «@» можно добавить в начале.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        msf_code, audit_code = generate_registration_codes()
        registration = {
            **self.choices,
            "callsign": callsign,
            "roblox_username": roblox_username,
            "comment": self.comment.value.strip(),
            "msf_code": msf_code,
            "audit_code": audit_code,
        }
        await create_ticket(
            interaction,
            "registration",
            {
                "callsign": callsign,
                "position": "Не указано",
                "subject": registration["corps"],
                "details": "Первичная регистрация участника.",
                "evidence": registration["comment"] or "Не указано",
            },
            registration_data=registration,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(
            "Ошибка обработки регистрационной формы",
            exc_info=(type(error), error, error.__traceback__),
        )
        view = build_v2_view(
            "Ошибка регистрации",
            "Не удалось обработать регистрационные сведения. Повторите заполнение формы.",
            accent_color=0xC0392B,
        )
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)


class MainTicketPanelLayoutView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)

        async def open_form(interaction: discord.Interaction, ticket_type: str) -> None:
            await interaction.response.send_modal(TicketSubmissionModal(ticket_type))

        async def open_registration(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(
                view=RegistrationSelectionLayout(interaction.user.id),
                ephemeral=True,
            )

        buttons = [
            RoutedButton(
                lambda interaction: open_form(interaction, "admin_complaint"),
                label="А. Жалоба",
                emoji="🛡️",
                style=discord.ButtonStyle.danger,
                custom_id="verna:panel:admin_complaint",
            ),
            RoutedButton(
                lambda interaction: open_form(interaction, "op_complaint"),
                label="О. Жалоба",
                emoji="👤",
                style=discord.ButtonStyle.primary,
                custom_id="verna:panel:op_complaint",
            ),
            RoutedButton(
                lambda interaction: open_form(interaction, "application"),
                label="Заявление",
                emoji="📑",
                style=discord.ButtonStyle.success,
                custom_id="verna:panel:application",
            ),
            RoutedButton(
                lambda interaction: open_form(interaction, "suggestion"),
                label="Идея",
                emoji="💡",
                style=discord.ButtonStyle.success,
                custom_id="verna:panel:suggestion",
            ),
            RoutedButton(
                open_registration,
                label="Регистрация",
                emoji="📝",
                style=discord.ButtonStyle.primary,
                custom_id="verna:panel:registration",
            ),
            RoutedButton(
                lambda interaction: open_form(interaction, "diplomacy"),
                label="Дипломатия",
                emoji="🤝",
                style=discord.ButtonStyle.secondary,
                custom_id="verna:panel:diplomacy",
            ),
        ]

        self.add_item(
            build_v2_container(
                "Система обращений ЧВК «MSF-043»",
                "Выберите категорию обращения. После выбора откроется форма. "
                "Заполненные сведения будут сохранены в приватном канале обращения.\n\n"
                "**Категории:**\n"
                "🛡️ Административная жалоба — обращения на должностных лиц.\n"
                "👤 Оперативная жалоба — обращения на оперативный состав.\n"
                "📑 Заявление — кадровые и организационные вопросы.\n"
                "💡 Идея — предложения по развитию Компании.\n"
                "📝 Регистрация — первичная регистрация участника.\n"
                "🤝 Дипломатия — обращения внешних организаций.",
                accent_color=0x252A34,
                rows=[buttons[:3], buttons[3:]],
            )
        )


class TicketControlLayoutView(discord.ui.LayoutView):
    def __init__(self, title: str = "Управление обращением", body: str = "Используйте кнопки для управления обращением."):
        super().__init__(timeout=None)

        async def close_callback(interaction: discord.Interaction) -> None:
            ticket = await database.get_ticket(interaction.channel_id)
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
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            await close_ticket(interaction, ticket)

        async def log_callback(interaction: discord.Interaction) -> None:
            if not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Получить транскрипт могут только администраторы."),
                    ephemeral=True,
                )
                return
            await send_transcript(interaction)

        async def delete_callback(interaction: discord.Interaction) -> None:
            if not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Удалять обращения могут только администраторы."),
                    ephemeral=True,
                )
                return
            await send_delete_confirmation(interaction)

        self.add_item(
            build_v2_container(
                title,
                body,
                accent_color=0x4C83C3,
                rows=[[
                    RoutedButton(
                        close_callback,
                        label="Закрыть обращение",
                        emoji="🔒",
                        style=discord.ButtonStyle.danger,
                        custom_id="verna:ticket:close",
                    ),
                    RoutedButton(
                        log_callback,
                        label="Получить транскрипт",
                        emoji="📋",
                        style=discord.ButtonStyle.secondary,
                        custom_id="verna:ticket:log",
                    ),
                    RoutedButton(
                        delete_callback,
                        label="Удалить обращение",
                        emoji="🗑️",
                        style=discord.ButtonStyle.danger,
                        custom_id="verna:ticket:delete",
                    ),
                ]],
            )
        )


class ClosedTicketLayoutView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)

        async def reopen_callback(interaction: discord.Interaction) -> None:
            ticket = await database.get_ticket(interaction.channel_id)
            if ticket is None:
                await interaction.response.send_message(
                    view=build_v2_view("Обращение не найдено", "Этот канал не зарегистрирован как обращение."),
                    ephemeral=True,
                )
                return
            if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Повторно открыть обращение может его автор или администратор."),
                    ephemeral=True,
                )
                return
            if ticket["status"] != "closed":
                await interaction.response.send_message(
                    view=build_v2_view("Обращение уже открыто", "Повторное открытие не требуется."),
                    ephemeral=True,
                )
                return
            channel = interaction.channel
            guild = interaction.guild
            if not isinstance(channel, discord.TextChannel) or guild is None:
                await interaction.response.send_message(
                    view=build_v2_view("Ошибка открытия", "Не удалось определить канал обращения."),
                    ephemeral=True,
                )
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
            await interaction.response.edit_message(
                view=TicketControlLayoutView(
                    "Обращение открыто",
                    "Обращение вновь доступно автору и уполномоченным сотрудникам.",
                )
            )

        async def log_callback(interaction: discord.Interaction) -> None:
            if not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Получить транскрипт могут только администраторы."),
                    ephemeral=True,
                )
                return
            await send_transcript(interaction)

        async def delete_callback(interaction: discord.Interaction) -> None:
            if not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Удалять обращения могут только администраторы."),
                    ephemeral=True,
                )
                return
            await send_delete_confirmation(interaction)

        self.add_item(
            build_v2_container(
                "Обращение закрыто",
                "Автор может открыть обращение повторно. Администратор может получить транскрипт или удалить канал.",
                accent_color=0x777777,
                rows=[[
                    RoutedButton(
                        reopen_callback,
                        label="Открыть обращение",
                        emoji="🔓",
                        style=discord.ButtonStyle.success,
                        custom_id="verna:ticket:reopen",
                    ),
                    RoutedButton(
                        log_callback,
                        label="Получить транскрипт",
                        emoji="📋",
                        style=discord.ButtonStyle.secondary,
                        custom_id="verna:ticket:closed:log",
                    ),
                    RoutedButton(
                        delete_callback,
                        label="Удалить обращение",
                        emoji="🗑️",
                        style=discord.ButtonStyle.danger,
                        custom_id="verna:ticket:closed:delete",
                    ),
                ]],
            )
        )


class DeleteConfirmationLayoutView(discord.ui.LayoutView):
    def __init__(self, channel_id: int):
        super().__init__(timeout=60)
        self.channel_id = channel_id

        async def confirm_callback(interaction: discord.Interaction) -> None:
            if not is_admin(interaction.user):
                await interaction.response.send_message(
                    view=build_v2_view("Недостаточно прав", "Подтвердить удаление может только администратор."),
                    ephemeral=True,
                )
                return
            channel = interaction.guild.get_channel(self.channel_id) if interaction.guild else None
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.edit_message(
                    view=build_v2_view("Канал недоступен", "Канал уже удалён или недоступен."),
                )
                return
            await interaction.response.defer(ephemeral=True)
            try:
                await channel.delete(reason=f"Удаление обращения администратором {interaction.user.id}")
            except discord.HTTPException:
                logger.exception("Не удалось удалить обращение %s", self.channel_id)
                await interaction.edit_original_response(
                    view=build_v2_view(
                        "Не удалось удалить обращение",
                        "Проверьте права бота на управление каналами и повторите попытку.",
                        accent_color=0xC0392B,
                    )
                )
                return
            await database.set_status(self.channel_id, "deleted")
            await interaction.edit_original_response(
                view=build_v2_view("Обращение удалено", "Канал обращения удалён."),
            )
            logger.info("Обращение %s удалено пользователем %s", self.channel_id, interaction.user.id)
            self.stop()

        async def cancel_callback(interaction: discord.Interaction) -> None:
            await interaction.response.edit_message(
                view=build_v2_view("Удаление отменено", "Канал обращения не изменён."),
            )
            self.stop()

        self.add_item(
            build_v2_container(
                "Подтверждение удаления",
                "Канал будет удалён без возможности восстановления. Подтвердите действие.",
                accent_color=0xC0392B,
                rows=[[
                    RoutedButton(
                        confirm_callback,
                        label="Подтвердить удаление",
                        emoji="🗑️",
                        style=discord.ButtonStyle.danger,
                        custom_id=f"verna:delete:confirm:{self.channel_id}",
                    ),
                    RoutedButton(
                        cancel_callback,
                        label="Отменить",
                        emoji="✖️",
                        style=discord.ButtonStyle.secondary,
                        custom_id=f"verna:delete:cancel:{self.channel_id}",
                    ),
                ]],
            )
        )


async def send_delete_confirmation(interaction: discord.Interaction) -> None:
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message(
            view=build_v2_view("Удаление обращения", "Команда доступна только в текстовом канале обращения."),
            ephemeral=True,
        )
        return
    ticket = await database.get_ticket(interaction.channel.id)
    if ticket is None or ticket["status"] == "deleted":
        await interaction.response.send_message(
            view=build_v2_view("Удаление обращения", "Канал не зарегистрирован как активное обращение."),
            ephemeral=True,
        )
        return
    await interaction.response.send_message(
        view=DeleteConfirmationLayoutView(interaction.channel.id),
        ephemeral=True,
    )


@dataclass(slots=True)
class ReviewDraft:
    owner_id: int
    ratings: dict[str, int] = field(default_factory=dict)
    comments: dict[str, str] = field(default_factory=dict)
    narrative: dict[str, str] = field(default_factory=dict)


REVIEW_CATEGORIES = (
    {
        "key": "command_chain",
        "title": "Цепь командования и подчинения",
        "prompt": "Оцените ясность и эффективность цепи командования (1 — низкая, 5 — высокая).",
        "comment_label": "Примечание",
        "comment_limit": 256,
    },
    {
        "key": "roles",
        "title": "Роли и обязанности",
        "prompt": "Оцените, насколько чётко определены роли участников в операциях (1 — низкая, 5 — высокая).",
        "comment_label": "Примеры неоднозначных ситуаций",
        "comment_limit": 512,
    },
    {
        "key": "corps_coordination",
        "title": "Координация между корпусами",
        "prompt": "Оцените эффективность координации между корпусами (1 — низкая, 5 — высокая).",
        "comment_label": "Предложения по улучшению взаимодействия",
        "comment_limit": 128,
    },
    {
        "key": "rules",
        "title": "Ясность правил и запретов",
        "prompt": "Оцените ясность правил и запретов (1 — низкая, 5 — высокая).",
        "comment_label": "Примеры неясных положений устава",
        "comment_limit": 128,
    },
    {
        "key": "discipline",
        "title": "Справедливость дисциплинарных взысканий",
        "prompt": "Оцените справедливость и прозрачность дисциплинарных взысканий (1 — низкая, 5 — высокая).",
        "comment_label": "Комментарий",
        "comment_limit": 128,
    },
    {
        "key": "complaints",
        "title": "Проверка жалоб и вынесение решений",
        "prompt": "Оцените эффективность механизмов проверки жалоб и вынесения решений (1 — низкая, 5 — высокая).",
        "comment_label": "Рекомендации по оптимизации",
        "comment_limit": 512,
    },
    {
        "key": "training",
        "title": "Подготовка к операциям",
        "prompt": "Оцените достаточность подготовки к операциям (1 — низкая, 5 — высокая).",
        "comment_label": "Области, требующие улучшения",
        "comment_limit": 256,
    },
    {
        "key": "tactics",
        "title": "Теория и практика тактических действий",
        "prompt": "Оцените соответствие теории и практики в тактических действиях (1 — низкая, 5 — высокая).",
        "comment_label": "Примеры несоответствий",
        "comment_limit": 128,
    },
    {
        "key": "communications",
        "title": "Надёжность каналов связи",
        "prompt": "Оцените надёжность каналов связи (1 — низкая, 5 — высокая).",
        "comment_label": "Проблемы",
        "comment_limit": 128,
    },
    {
        "key": "resources",
        "title": "Доступность документов и внутренних систем",
        "prompt": "Оцените доступность документов, баз данных и инструкций (1 — низкая, 5 — высокая).",
        "comment_label": "Критические недостатки",
        "comment_limit": 256,
    },
)


class ReviewContinueLayoutView(discord.ui.LayoutView):
    def __init__(self, draft: ReviewDraft, next_page: int):
        super().__init__(timeout=900)
        self.draft = draft
        self.next_page = next_page
        if next_page < 5:
            progress = f"Оценочные показатели: раздел {next_page + 1} из 5."
        else:
            progress = "Остался последний раздел: сильные стороны, основные проблемы и предложения по реформированию."

        async def continue_callback(interaction: discord.Interaction) -> None:
            await interaction.response.send_modal(
                ReviewNarrativeModal(draft)
                if next_page == 5
                else ReviewRatingModal(draft, next_page)
            )

        async def cancel_callback(interaction: discord.Interaction) -> None:
            await interaction.response.edit_message(
                view=build_v2_view("Заполнение отменено", "Черновик рецензии не опубликован."),
            )
            self.stop()

        self.add_item(
            build_v2_container(
                "Рецензия · продолжение",
                progress + "\nНажмите «Продолжить», чтобы открыть следующий раздел. До публикации ответы остаются только в текущем сеансе.",
                accent_color=0x9B59B6,
                rows=[[
                    RoutedButton(
                        continue_callback,
                        label="Продолжить",
                        emoji="➡️",
                        style=discord.ButtonStyle.primary,
                        custom_id=f"verna:review:continue:{uuid.uuid4().hex}",
                    ),
                    RoutedButton(
                        cancel_callback,
                        label="Отменить",
                        emoji="✖️",
                        style=discord.ButtonStyle.secondary,
                        custom_id=f"verna:review:cancel:{uuid.uuid4().hex}",
                    ),
                ]],
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.draft.owner_id:
            await interaction.response.send_message(
                view=build_v2_view("Форма занята", "Продолжить заполнение может только её автор."),
                ephemeral=True,
            )
            return False
        return True


class ReviewRatingModal(discord.ui.Modal):
    def __init__(self, draft: ReviewDraft, page: int):
        super().__init__(title=f"Рецензия · оценки {page + 1}/5", timeout=1800)
        self.draft = draft
        self.page = page
        self.inputs: dict[str, tuple[discord.ui.RadioGroup, discord.ui.TextInput]] = {}

        for item in REVIEW_CATEGORIES[page * 2:page * 2 + 2]:
            rating = discord.ui.RadioGroup(
                options=[
                    discord.RadioGroupOption(label=str(number), value=str(number))
                    for number in range(1, 6)
                ],
                required=True,
            )
            comment = discord.ui.TextInput(
                style=discord.TextStyle.paragraph,
                placeholder=f"Необязательно, до {item['comment_limit']} символов.",
                max_length=item["comment_limit"],
                required=False,
            )
            self.add_item(
                discord.ui.Label(
                    text=item["title"],
                    description=item["prompt"],
                    component=rating,
                )
            )
            self.add_item(
                discord.ui.Label(
                    text=item["comment_label"],
                    description=f"Комментарий к показателю «{item['title']}».",
                    component=comment,
                )
            )
            self.inputs[item["key"]] = (rating, comment)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        for item in REVIEW_CATEGORIES[self.page * 2:self.page * 2 + 2]:
            rating_input, comment_input = self.inputs[item["key"]]
            rating_value = str(rating_input.value or "").strip()
            if rating_value not in {"1", "2", "3", "4", "5"}:
                await interaction.response.send_message(
                    view=build_v2_view(
                        "Не указана оценка",
                        f"Выберите оценку от 1 до 5 для показателя «{item['title']}».",
                        accent_color=0xC0392B,
                    ),
                    ephemeral=True,
                )
                return
            self.draft.ratings[item["key"]] = int(rating_value)
            self.draft.comments[item["key"]] = comment_input.value.strip()

        await interaction.response.send_message(
            view=ReviewContinueLayoutView(self.draft, self.page + 1),
            ephemeral=True,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(
            "Ошибка формы рецензии",
            exc_info=(type(error), error, error.__traceback__),
        )
        await interaction.response.send_message(
            view=build_v2_view(
                "Ошибка формы рецензии",
                "Не удалось сохранить ответы этого раздела. Откройте раздел повторно.",
                accent_color=0xC0392B,
            ),
            ephemeral=True,
        )


class ReviewNarrativeModal(discord.ui.Modal):
    def __init__(self, draft: ReviewDraft):
        super().__init__(title="Рецензия · общие выводы", timeout=1800)
        self.draft = draft
        self.strengths = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Сильные стороны ЧВК «MSF-043», до 1024 символов.",
            max_length=1024,
            required=False,
        )
        self.problems = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Основные проблемы ЧВК «MSF-043», до 1024 символов.",
            max_length=1024,
            required=False,
        )
        self.reforms = discord.ui.TextInput(
            style=discord.TextStyle.paragraph,
            placeholder="Предложения по реформированию ЧВК «MSF-043», до 1024 символов.",
            max_length=1024,
            required=False,
        )
        self.add_item(discord.ui.Label(text="Сильные стороны MSF-043", component=self.strengths))
        self.add_item(discord.ui.Label(text="Основные проблемы MSF-043", component=self.problems))
        self.add_item(discord.ui.Label(text="Предложения по реформированию", component=self.reforms))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        self.draft.narrative = {
            "strengths": self.strengths.value.strip(),
            "problems": self.problems.value.strip(),
            "reforms": self.reforms.value.strip(),
        }
        await publish_review(interaction, self.draft)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logger.error(
            "Ошибка заключительного раздела рецензии",
            exc_info=(type(error), error, error.__traceback__),
        )
        await interaction.response.send_message(
            view=build_v2_view(
                "Ошибка формы рецензии",
                "Не удалось обработать заключительный раздел. Повторите заполнение.",
                accent_color=0xC0392B,
            ),
            ephemeral=True,
        )


async def publish_review(interaction: discord.Interaction, draft: ReviewDraft) -> None:
    if interaction.guild_id != GUILD_ID:
        await interaction.response.send_message(
            view=build_v2_view("Рецензия не опубликована", "Форма доступна только на рабочем сервере."),
            ephemeral=True,
        )
        return
    channel = interaction.client.get_channel(REVIEW_SUBMISSION_CHANNEL_ID)
    if not isinstance(channel, discord.TextChannel):
        try:
            channel = await interaction.client.fetch_channel(REVIEW_SUBMISSION_CHANNEL_ID)
        except discord.HTTPException:
            channel = None
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            view=build_v2_view(
                "Рецензия не опубликована",
                "Канал приёма рецензий недоступен. Сообщите администрации.",
                accent_color=0xC0392B,
            ),
            ephemeral=True,
        )
        return

    review_id = secrets.token_hex(3).upper()
    rating_lines = []
    for item in REVIEW_CATEGORIES:
        rating = draft.ratings.get(item["key"], 0)
        comment = draft.comments.get(item["key"], "").strip() or "—"
        rating_lines.append(
            f"## {item['title']}\n"
            f"**Оценка:** {rating}/5\n"
            f"**{item['comment_label']}:** {comment}"
        )
    first_part = (
        f"**Номер рецензии:** {review_id}\n"
        "**Подача:** анонимная\n\n"
        + "\n\n".join(rating_lines)
    )
    narrative_labels = (
        ("strengths", "Сильные стороны ЧВК «MSF-043»"),
        ("problems", "Основные проблемы ЧВК «MSF-043»"),
        ("reforms", "Предложения по реформированию ЧВК «MSF-043»"),
    )
    narrative_lines = [
        f"## {label}\n{draft.narrative.get(key, '').strip() or 'Не указано'}"
        for key, label in narrative_labels
    ]
    second_part = (
        f"**Номер рецензии:** {review_id} · продолжение\n\n"
        + "\n\n".join(narrative_lines)
    )

    combined_part = f"{first_part}\n\n{second_part}"
    if len(f"# Анонимная рецензия\n\n{combined_part}") <= 4000:
        review_views = [
            build_v2_view(
                "Анонимная рецензия",
                combined_part,
                accent_color=0x9B59B6,
            )
        ]
    else:
        review_views = [
            build_v2_view(
                "Анонимная рецензия",
                first_part,
                accent_color=0x9B59B6,
            ),
            build_v2_view(
                "Анонимная рецензия · общие выводы",
                second_part,
                accent_color=0x9B59B6,
            ),
        ]

    try:
        for review_view in review_views:
            await channel.send(
                view=review_view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
    except (discord.HTTPException, ValueError):
        logger.exception("Не удалось опубликовать анонимную рецензию")
        await interaction.response.send_message(
            view=build_v2_view(
                "Рецензия не опубликована",
                "Discord не принял сообщение. Проверьте права Verna на отправку сообщений в канале рецензий.",
                accent_color=0xC0392B,
            ),
            ephemeral=True,
        )
        return

    await interaction.response.send_message(
        view=build_v2_view(
            "Рецензия отправлена",
            "Ответы опубликованы без указания имени отправителя.",
            accent_color=0x45A66B,
        ),
        ephemeral=True,
    )


class ReviewPanelLayoutView(discord.ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=None)

        async def open_review(interaction: discord.Interaction) -> None:
            if interaction.guild_id != GUILD_ID:
                await interaction.response.send_message(
                    view=build_v2_view("Рецензия недоступна", "Форма доступна только на рабочем сервере."),
                    ephemeral=True,
                )
                return
            draft = ReviewDraft(owner_id=interaction.user.id)
            await interaction.response.send_modal(ReviewRatingModal(draft, 0))

        self.add_item(
            build_v2_container(
                "Рецензия деятельности ЧВК «MSF-043»",
                "Заполните форму оценки организационных и служебных процессов Компании.\n\n"
                "Рецензии публикуются без имени и Discord-ID отправителя. Не включайте в ответы сведения, по которым можно установить вашу личность.",
                accent_color=0x9B59B6,
                rows=[[
                    RoutedButton(
                        open_review,
                        label="📝・Написать рецензию",
                        style=discord.ButtonStyle.primary,
                        custom_id="verna:review:open",
                    )
                ]],
            )
        )


class LegacyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _open(self, interaction: discord.Interaction, ticket_type: str) -> None:
        await interaction.response.send_modal(TicketSubmissionModal(ticket_type))

    async def _registration(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            view=RegistrationSelectionLayout(interaction.user.id),
            ephemeral=True,
        )

    @discord.ui.button(label="А. Жалоба", custom_id="aegis:open:admin_complaint")
    async def old_admin_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "admin_complaint")

    @discord.ui.button(label="О. Жалоба", custom_id="aegis:open:op_complaint")
    async def old_op_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "op_complaint")

    @discord.ui.button(label="Заявление", custom_id="aegis:open:application")
    async def old_application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "application")

    @discord.ui.button(label="Идея", custom_id="aegis:open:suggestion")
    async def old_suggestion(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "suggestion")

    @discord.ui.button(label="Регистрация", custom_id="aegis:open:registration")
    async def old_registration(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._registration(interaction)

    @discord.ui.button(label="Дипломатия", custom_id="aegis:open:diplomacy")
    async def old_diplomacy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "diplomacy")

    @discord.ui.button(label="А.Жалоба", custom_id="btn_admin_complaint")
    async def legacy_admin_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "admin_complaint")

    @discord.ui.button(label="О.Жалоба", custom_id="btn_op_complaint")
    async def legacy_op_complaint(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "op_complaint")

    @discord.ui.button(label="Заявление", custom_id="btn_application")
    async def legacy_application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "application")

    @discord.ui.button(label="Идея", custom_id="btn_suggestion")
    async def legacy_suggestion(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "suggestion")

    @discord.ui.button(label="Регистрация", custom_id="btn_registration")
    async def legacy_registration(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._registration(interaction)

    @discord.ui.button(label="Дипломатия", custom_id="btn_diplomacy")
    async def legacy_diplomacy(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._open(interaction, "diplomacy")


class LegacyTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _close(self, interaction: discord.Interaction) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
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

    async def _reopen(self, interaction: discord.Interaction) -> None:
        ticket = await database.get_ticket(interaction.channel_id)
        if ticket is None:
            await interaction.response.send_message(
                view=build_v2_view("Обращение не найдено", "Этот канал не зарегистрирован как обращение."),
                ephemeral=True,
            )
            return
        if interaction.user.id != int(ticket["user_id"]) and not is_admin(interaction.user):
            await interaction.response.send_message(
                view=build_v2_view("Недостаточно прав", "Повторно открыть обращение может его автор или администратор."),
                ephemeral=True,
            )
            return
        if ticket["status"] != "closed":
            await interaction.response.send_message(
                view=build_v2_view("Обращение уже открыто", "Повторное открытие не требуется."),
                ephemeral=True,
            )
            return
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or guild is None:
            await interaction.response.send_message(
                view=build_v2_view("Ошибка открытия", "Не удалось определить канал обращения."),
                ephemeral=True,
            )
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
        try:
            await interaction.response.edit_message(
                content=None,
                embeds=[],
                attachments=[],
                view=TicketControlLayoutView(
                    "Обращение открыто",
                    "Обращение вновь доступно для обсуждения.",
                ),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.exception("Не удалось обновить панель закрытого обращения %s", channel.id)
            if interaction.response.is_done():
                await interaction.followup.send(
                    view=build_v2_view(
                        "Обращение открыто",
                        "Статус изменён, но не удалось обновить прежнюю панель. Обратитесь к администратору.",
                        accent_color=0xC58B35,
                    ),
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    view=build_v2_view(
                        "Обращение открыто",
                        "Статус изменён, но не удалось обновить прежнюю панель. Обратитесь к администратору.",
                        accent_color=0xC58B35,
                    ),
                    ephemeral=True,
                )

    async def _log(self, interaction: discord.Interaction) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message(
                view=build_v2_view("Недостаточно прав", "Получить транскрипт могут только администраторы."),
                ephemeral=True,
            )
            return
        await send_transcript(interaction)

    async def _delete(self, interaction: discord.Interaction) -> None:
        if not is_admin(interaction.user):
            await interaction.response.send_message(
                view=build_v2_view("Недостаточно прав", "Удалять обращения могут только администраторы."),
                ephemeral=True,
            )
            return
        await send_delete_confirmation(interaction)

    @discord.ui.button(label="Закрыть тикет", custom_id="aegis:ticket:close")
    async def old_close(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._close(interaction)

    @discord.ui.button(label="Открыть тикет", custom_id="aegis:ticket:reopen")
    async def old_reopen(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._reopen(interaction)

    @discord.ui.button(label="Логирование", custom_id="aegis:ticket:log")
    async def old_log(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._log(interaction)

    @discord.ui.button(label="Удалить тикет", custom_id="aegis:ticket:delete")
    async def old_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._delete(interaction)

    @discord.ui.button(label="Открыть тикет", custom_id="aegis:ticket:closed:reopen")
    async def old_closed_reopen(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._reopen(interaction)

    @discord.ui.button(label="Логирование", custom_id="aegis:ticket:closed:log")
    async def old_closed_log(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._log(interaction)

    @discord.ui.button(label="Удалить тикет", custom_id="aegis:ticket:closed:delete")
    async def old_closed_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._delete(interaction)

    @discord.ui.button(label="Закрыть тикет", custom_id="btn_close_ticket")
    async def legacy_close(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._close(interaction)

    @discord.ui.button(label="Открыть тикет", custom_id="btn_reopen_ticket")
    async def legacy_reopen(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._reopen(interaction)

    @discord.ui.button(label="Логирование", custom_id="btn_log_ticket")
    async def legacy_log(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._log(interaction)

    @discord.ui.button(label="Удалить тикет", custom_id="btn_delete_ticket")
    async def legacy_delete(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._delete(interaction)
