from __future__ import annotations

import asyncio
import io
import logging
from datetime import datetime, timezone
from typing import Any

import discord

from .config import (
    ADMIN_ROLE_IDS,
    DEFAULT_THUMBNAIL,
    GD_ROLE_ID,
    GUILD_ID,
    HISTORY_LIMIT,
    LOG_CHANNEL_ID,
    MAX_TRANSCRIPT_BYTES,
    MSF_ROLE_ID,
    OD_ROLE_ID,
    SKIVR_ROLE_ID,
    TICKET_CATEGORY_ID,
    TICKET_LIMIT,
    TICKET_LIMITS,
    TICKET_TYPES,
    safe_channel_part,
)
from .database import database, utc_now
from .registration import format_registration_time
from .ui import build_v2_view

logger = logging.getLogger("verna.services")
ticket_creation_lock = asyncio.Lock()


def is_admin(member: discord.abc.User | discord.Member) -> bool:
    roles = getattr(member, "roles", ())
    return any(getattr(role, "id", None) in ADMIN_ROLE_IDS for role in roles)


def split_text(text: str, limit: int) -> list[bytes]:
    chunks: list[bytes] = []
    current: list[str] = []
    current_size = 0
    for character in text:
        size = len(character.encode("utf-8"))
        if current and current_size + size > limit:
            chunks.append("".join(current).encode("utf-8"))
            current = []
            current_size = 0
        current.append(character)
        current_size += size
    if current or not chunks:
        chunks.append("".join(current).encode("utf-8"))
    return chunks


def _registration_message(
    user: discord.Member,
    registration: dict[str, str],
) -> tuple[str, list[discord.Role]]:
    role_ids = (GD_ROLE_ID, OD_ROLE_ID, SKIVR_ROLE_ID)
    roles = [
        role
        for role_id in role_ids
        if (role := user.guild.get_role(role_id)) is not None
    ]
    role_mentions = " ".join(f"<@&{role_id}>" for role_id in role_ids)
    body = (
        f"{user.mention} {role_mentions}\n\n"
        f"**Личный Discord-никнейм:** {user.name}\n"
        f"**Discord-ID:** {user.id}\n"
        f"**MSF-D-Код:** {registration['msf_code']}\n"
        f"**MSF-Аудит:** {registration['audit_code']}\n"
        f"**Дата и время регистрации (МСК):** {format_registration_time()}\n\n"
        "## Регистрационные сведения\n"
        f"**Позывной:** {registration['callsign']}\n"
        f"**Никнейм Roblox:** {registration['roblox_username']}\n"
        f"**Корпус:** {registration['corps']}\n"
        f"**Формирование:** {registration.get('formation') or 'Не указано'}\n"
        f"**Вступление в иной субъект:** {registration['external_subject']}\n"
        f"**Комментарий:** {registration.get('comment') or 'Не указано'}"
    )
    return body, roles


async def create_ticket(
    interaction: discord.Interaction,
    ticket_type: str,
    submitted: dict[str, str],
    registration_data: dict[str, str] | None = None,
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.followup.send(
            view=build_v2_view("Создание обращения", "Создавать обращения можно только на сервере."),
            ephemeral=True,
        )
        return
    if interaction.guild.id != GUILD_ID:
        await interaction.followup.send(
            view=build_v2_view("Создание обращения", "Система обращений не настроена для этого сервера."),
            ephemeral=True,
        )
        return

    from .views import TicketControlLayoutView

    ticket_data = TICKET_TYPES[ticket_type]
    user = interaction.user
    client = interaction.client
    channel: discord.TextChannel | None = None

    async with ticket_creation_lock:
        current_count = await database.monthly_count()
        if current_count >= TICKET_LIMIT:
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    f"Достигнут установленный месячный предел обращений: {TICKET_LIMIT}.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return

        active_count = await database.active_count(user.id, ticket_type)
        limit = TICKET_LIMITS[ticket_type]
        if active_count >= limit:
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    f"Достигнут лимит активных обращений этой категории: {active_count}/{limit}.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            return

        category = interaction.guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    "Категория обращений не найдена. Проверьте переменную TICKET_CATEGORY_ID.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            logger.error("Категория обращений %s не найдена на сервере %s", TICKET_CATEGORY_ID, interaction.guild.id)
            return

        bot_member = interaction.guild.get_member(client.user.id) if client.user else None
        if bot_member is None:
            await interaction.followup.send(
                view=build_v2_view("Создание обращения", "Не удалось определить участника Verna на сервере."),
                ephemeral=True,
            )
            return

        channel_name = f"{ticket_data.prefix}-{safe_channel_part(user.name)}"[:95]
        if discord.utils.get(interaction.guild.text_channels, name=channel_name) is not None:
            channel_name = f"{channel_name[:82]}-{user.id % 100000:05d}"

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            bot_member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True,
            ),
        }
        for role_id in ADMIN_ROLE_IDS:
            role = interaction.guild.get_role(role_id)
            if role is not None:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    attach_files=True,
                    embed_links=True,
                )

        try:
            channel = await interaction.guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"Verna | {ticket_type} | {user.id}",
                reason=f"Создание обращения Verna: {ticket_type}; пользователь {user}",
            )
            try:
                await database.add_ticket(user.id, user.name, ticket_type, channel.id, channel.name)
            except Exception:
                await channel.delete(reason="Отмена создания: не удалось сохранить обращение в базе данных")
                raise
        except discord.Forbidden:
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    "У Verna недостаточно прав для создания приватного канала. Проверьте разрешение «Управление каналами».",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            logger.exception("Недостаточно прав для создания обращения")
            return
        except discord.HTTPException:
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    "Discord не смог создать канал. Проверьте права бота и повторите попытку.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            logger.exception("Ошибка Discord API при создании обращения")
            return
        except Exception:
            await interaction.followup.send(
                view=build_v2_view(
                    "Создание обращения",
                    "Не удалось сохранить обращение. Администрация уведомлена.",
                    accent_color=0xC0392B,
                ),
                ephemeral=True,
            )
            logger.exception("Ошибка создания обращения и записи в базу")
            return

    if channel is None:
        return

    if ticket_type == "registration" and registration_data is not None:
        body, roles = _registration_message(user, registration_data)
        allowed_mentions = discord.AllowedMentions(users=[user], roles=roles)
        title = "Регистрация участника ЧВК «MSF-043»"
        thumbnail = user.display_avatar.url
        accent = ticket_data.color
    else:
        body = (
            f"{user.mention}\n\n"
            f"{ticket_data.description}\n\n"
            f"**Заявитель:** {user.mention} ({user.id})\n"
            f"**Позывной / наименование:** {submitted.get('callsign', 'Не указано')}\n"
            f"**Должность / статус:** {submitted.get('position', 'Не указано')}\n"
            f"**Объект обращения:** {submitted.get('subject', 'Не указано')}\n"
            f"**Суть обращения:** {submitted.get('details', 'Не указано')}\n"
            f"**Обоснование / доказательства / ссылки:** {submitted.get('evidence', 'Не приложено')}"
        )
        allowed_mentions = discord.AllowedMentions(users=[user])
        title = f"{ticket_data.emoji} {ticket_data.title}"
        thumbnail = DEFAULT_THUMBNAIL
        accent = ticket_data.color

    try:
        await channel.send(
            view=build_v2_view(
                title,
                body,
                accent_color=accent,
                thumbnail=thumbnail,
                rows=[
                    [
                        discord.ui.Button(
                            label="Закрыть обращение",
                            emoji="🔒",
                            style=discord.ButtonStyle.danger,
                            custom_id="verna:ticket:close",
                        ),
                        discord.ui.Button(
                            label="Получить транскрипт",
                            emoji="📋",
                            style=discord.ButtonStyle.secondary,
                            custom_id="verna:ticket:log",
                        ),
                        discord.ui.Button(
                            label="Удалить обращение",
                            emoji="🗑️",
                            style=discord.ButtonStyle.danger,
                            custom_id="verna:ticket:delete",
                        ),
                    ]
                ],
            ),
            allowed_mentions=allowed_mentions,
        )
    except discord.HTTPException:
        logger.exception("Канал создан, но первоначальное сообщение не отправлено: %s", channel.id)
        await interaction.followup.send(
            view=build_v2_view(
                "Обращение создано частично",
                f"Канал {channel.mention} создан и зарегистрирован, но Verna не смогла отправить начальное сообщение. Проверьте разрешение «Отправлять сообщения».",
                accent_color=0xC58B35,
            ),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return

    await interaction.followup.send(
        view=build_v2_view("Обращение создано", f"Приватный канал: {channel.mention}."),
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )
    logger.info("Создано обращение %s для пользователя %s: %s", channel.id, user.id, ticket_type)


async def close_ticket(interaction: discord.Interaction, ticket: dict[str, Any]) -> None:
    channel = interaction.channel
    guild = interaction.guild
    if not isinstance(channel, discord.TextChannel) or guild is None:
        await interaction.followup.send(
            view=build_v2_view("Закрытие обращения", "Не удалось определить канал обращения."),
            ephemeral=True,
        )
        return
    if ticket["status"] == "closed":
        await interaction.followup.send(
            view=build_v2_view("Закрытие обращения", "Обращение уже закрыто."),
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
            send_messages=False,
            read_message_history=True,
        )
    await database.set_status(channel.id, "closed")

    from .views import ClosedTicketLayoutView

    await channel.send(
        view=ClosedTicketLayoutView(),
        allowed_mentions=discord.AllowedMentions.none(),
    )

    if ticket["ticket_type"] == "suggestion":
        role = guild.get_role(MSF_ROLE_ID)
        if role is not None:
            await channel.set_permissions(role, view_channel=True, send_messages=True, read_message_history=True)
            await channel.send(
                view=build_v2_view(
                    "Обсуждение предложения",
                    f"Предложение доступно для обсуждения сотрудниками с ролью {role.mention}. Канал сохраняется до решения администрации.",
                    accent_color=0x45A66B,
                ),
                allowed_mentions=discord.AllowedMentions(roles=[role]),
            )

    if interaction.message is not None:
        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass

    await interaction.followup.send(
        view=build_v2_view("Обращение закрыто", "Автор может открыть его повторно. Администратор может получить транскрипт или удалить канал."),
        ephemeral=True,
    )
    logger.info("Обращение %s закрыто пользователем %s", channel.id, interaction.user.id)


async def send_transcript(interaction: discord.Interaction) -> None:
    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message(
            view=build_v2_view("Транскрипт", "Получить транскрипт можно только из текстового канала обращения."),
            ephemeral=True,
        )
        return

    ticket = await database.get_ticket(channel.id)
    if ticket is None:
        await interaction.response.send_message(
            view=build_v2_view("Транскрипт", "Этот канал не зарегистрирован как обращение."),
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    lines = [
        f"Verna | Транскрипт обращения {channel.name}",
        f"ID канала: {channel.id}",
        f"Автор: {ticket['user_name']} ({ticket['user_id']})",
        f"Категория: {ticket['ticket_type']}",
        f"Создано: {ticket['created_at']}",
        f"Сформировано: {utc_now()}",
        "=" * 72,
    ]
    async for message in channel.history(limit=HISTORY_LIMIT, oldest_first=True):
        timestamp = message.created_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        lines.append(f"[{timestamp}] {message.author} ({message.author.id})")
        if message.content:
            lines.append(message.content)
        for attachment in message.attachments:
            lines.append(f"Вложение: {attachment.filename} | {attachment.url}")
        for embed in message.embeds:
            if embed.title:
                lines.append(f"Embed: {embed.title}")
            if embed.description:
                lines.append(embed.description)
        lines.append("-" * 72)

    parts = split_text("\n".join(lines), MAX_TRANSCRIPT_BYTES)
    client = interaction.client
    log_channel: discord.abc.Messageable | None = client.get_channel(LOG_CHANNEL_ID)
    if log_channel is None:
        try:
            log_channel = await client.fetch_channel(LOG_CHANNEL_ID)
        except discord.HTTPException:
            logger.exception("Канал логирования %s недоступен", LOG_CHANNEL_ID)

    sent_to_log = False
    if log_channel is not None:
        try:
            for index, part in enumerate(parts, 1):
                file = discord.File(io.BytesIO(part), filename=f"verna-{channel.id}-{index}.txt")
                await log_channel.send(
                    view=build_v2_view(
                        "Транскрипт обращения",
                        f"Канал: {channel.mention}\nЧасть: {index}/{len(parts)}",
                    ),
                    file=file,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            sent_to_log = True
        except discord.HTTPException:
            logger.exception("Не удалось отправить транскрипт в канал логов")

    sent_to_dm = False
    try:
        for index, part in enumerate(parts, 1):
            file = discord.File(io.BytesIO(part), filename=f"verna-{channel.id}-{index}.txt")
            await interaction.user.send(
                view=build_v2_view(
                    "Транскрипт обращения",
                    f"Канал: {channel.name}\nЧасть: {index}/{len(parts)}",
                ),
                file=file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        sent_to_dm = True
    except discord.Forbidden:
        logger.info("Личные сообщения пользователя %s закрыты", interaction.user.id)
    except discord.HTTPException:
        logger.exception("Не удалось отправить транскрипт в личные сообщения")

    if sent_to_log or sent_to_dm:
        destinations = []
        if sent_to_log:
            destinations.append("канал журналирования")
        if sent_to_dm:
            destinations.append("личные сообщения")
        await interaction.followup.send(
            view=build_v2_view("Транскрипт отправлен", f"Получатели: {', '.join(destinations)}."),
            ephemeral=True,
        )
    else:
        await interaction.followup.send(
            view=build_v2_view(
                "Не удалось отправить транскрипт",
                "Проверьте доступность канала журналирования и возможность отправки личных сообщений.",
                accent_color=0xC0392B,
            ),
            ephemeral=True,
        )
