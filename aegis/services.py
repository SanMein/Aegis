from __future__ import annotations

import asyncio
import io
import logging
from datetime import datetime, timezone
from typing import Any

import discord

from .config import (
    ADMIN_ROLE_IDS,
    FOOTER_TEXT,
    HISTORY_LIMIT,
    LOG_CHANNEL_ID,
    MAX_TRANSCRIPT_BYTES,
    MSF_ROLE_ID,
    TICKET_CATEGORY_ID,
    TICKET_LIMIT,
    TICKET_LIMITS,
    TICKET_TYPES,
    GUILD_ID,
    safe_channel_part,
)
from .database import database, utc_now

logger = logging.getLogger("aegis.services")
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


async def create_ticket(
    interaction: discord.Interaction,
    ticket_type: str,
    submitted: dict[str, str],
) -> None:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        await interaction.followup.send("Создавать обращения можно только на сервере.", ephemeral=True)
        return
    if interaction.guild.id != GUILD_ID:
        await interaction.followup.send("Система обращений не настроена для этого сервера.", ephemeral=True)
        return
    from .views import TicketControlView

    ticket_data = TICKET_TYPES[ticket_type]
    user = interaction.user
    client = interaction.client
    async with ticket_creation_lock:
        current_count = await database.monthly_count()
        if current_count >= TICKET_LIMIT:
            await interaction.followup.send(
                f"Достигнут установленный месячный предел обращений ({TICKET_LIMIT}).",
                ephemeral=True,
            )
            return
        active_count = await database.active_count(user.id, ticket_type)
        limit = TICKET_LIMITS[ticket_type]
        if active_count >= limit:
            await interaction.followup.send(
                f"Достигнут лимит активных обращений этой категории: {active_count}/{limit}.",
                ephemeral=True,
            )
            return
        category = interaction.guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.followup.send("Категория тикетов не найдена. Сообщите администрации.", ephemeral=True)
            logger.error("Категория тикетов %s не найдена на сервере %s", TICKET_CATEGORY_ID, interaction.guild.id)
            return
        bot_member = interaction.guild.get_member(client.user.id) if client.user else None
        if bot_member is None:
            await interaction.followup.send("Не удалось определить участника бота на сервере.", ephemeral=True)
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
                topic=f"Aegis | {ticket_type} | {user.id}",
                reason=f"Создание обращения {ticket_type} пользователем {user}",
            )
            try:
                await database.add_ticket(user.id, user.name, ticket_type, channel.id, channel.name)
            except Exception:
                await channel.delete(reason="Отмена создания: не удалось сохранить обращение в базе данных")
                raise
        except discord.Forbidden:
            await interaction.followup.send("Боту не хватает прав для создания приватного канала.", ephemeral=True)
            logger.exception("Недостаточно прав для создания тикета")
            return
        except discord.HTTPException:
            await interaction.followup.send("Discord не смог создать канал. Повторите попытку позднее.", ephemeral=True)
            logger.exception("Ошибка Discord API при создании тикета")
            return
        except Exception:
            await interaction.followup.send("Не удалось сохранить обращение. Администрация уведомлена.", ephemeral=True)
            logger.exception("Ошибка создания тикета и записи в базу")
            return
    embed = discord.Embed(
        title=f"{ticket_data.emoji} {ticket_data.title}",
        description=ticket_data.description,
        color=ticket_data.color,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Заявитель", value=f"{user.mention} ({user.id})", inline=False)
    embed.add_field(name="Позывной / наименование", value=submitted["callsign"], inline=True)
    embed.add_field(name="Должность / статус", value=submitted["position"], inline=True)
    embed.add_field(name="Объект обращения", value=submitted["subject"], inline=False)
    embed.add_field(name="Суть обращения", value=submitted["details"], inline=False)
    embed.add_field(name="Обоснование / доказательства / ссылки", value=submitted["evidence"], inline=False)
    if ticket_type == "registration":
        embed.add_field(
            name="Следующий этап регистрации",
            value="Проверьте данные и завершите процедуру на [официальной странице регистратуры](https://msfsuite.web.app/pages/register).",
            inline=False,
        )
    embed.set_footer(text=FOOTER_TEXT)
    try:
        await channel.send(
            content=user.mention,
            embed=embed,
            view=TicketControlView(),
            allowed_mentions=discord.AllowedMentions(users=[user]),
        )
    except discord.HTTPException:
        logger.exception("Канал создан, но первоначальное сообщение в тикете не отправлено: %s", channel.id)
    await interaction.followup.send(f"Обращение создано: {channel.mention}", ephemeral=True)
    logger.info("Создан тикет %s для %s (%s)", channel.id, user, ticket_type)


async def close_ticket(interaction: discord.Interaction, ticket: dict[str, Any]) -> None:
    channel = interaction.channel
    guild = interaction.guild
    if not isinstance(channel, discord.TextChannel) or guild is None:
        await interaction.followup.send("Не удалось определить канал тикета.", ephemeral=True)
        return
    if ticket["status"] == "closed":
        await interaction.followup.send("Тикет уже закрыт.", ephemeral=True)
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
    from .views import ClosedTicketView

    embed = discord.Embed(
        title="Тикет закрыт",
        description="Обращение закрыто. Автор может открыть его повторно, администратор может получить лог или удалить канал.",
        color=0x777777,
    )
    embed.set_footer(text=FOOTER_TEXT)
    await channel.send(embed=embed, view=ClosedTicketView())
    if ticket["ticket_type"] == "suggestion":
        role = guild.get_role(MSF_ROLE_ID)
        if role is not None:
            await channel.set_permissions(role, view_channel=True, send_messages=True, read_message_history=True)
            await channel.send(
                f"Предложение доступно для обсуждения сотрудниками с ролью {role.mention}. "
                "Канал не удаляется автоматически и сохраняется до решения администратора.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
    if interaction.message is not None:
        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass
    await interaction.followup.send("Тикет закрыт.", ephemeral=True)
    logger.info("Тикет %s закрыт пользователем %s", channel.id, interaction.user)


async def send_transcript(interaction: discord.Interaction) -> None:
    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message("Логирование доступно только в текстовом канале.", ephemeral=True)
        return
    ticket = await database.get_ticket(channel.id)
    if ticket is None:
        await interaction.response.send_message("Канал не зарегистрирован как тикет.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    lines = [
        f"Aegis | Транскрипт тикета {channel.name}",
        f"ID канала: {channel.id}",
        f"Автор: {ticket['user_name']} ({ticket['user_id']})",
        f"Категория: {ticket['ticket_type']}",
        f"Создан: {ticket['created_at']}",
        f"Сформирован: {utc_now()}",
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
                file = discord.File(io.BytesIO(part), filename=f"aegis-{channel.id}-{index}.txt")
                await log_channel.send(
                    content=f"Транскрипт тикета {channel.mention} | часть {index}/{len(parts)}",
                    file=file,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            sent_to_log = True
        except discord.HTTPException:
            logger.exception("Не удалось отправить транскрипт в канал логов")
    sent_to_dm = False
    try:
        for index, part in enumerate(parts, 1):
            file = discord.File(io.BytesIO(part), filename=f"aegis-{channel.id}-{index}.txt")
            await interaction.user.send(
                content=f"Транскрипт тикета {channel.name} | часть {index}/{len(parts)}",
                file=file,
            )
        sent_to_dm = True
    except discord.Forbidden:
        logger.info("Личные сообщения пользователя %s закрыты", interaction.user.id)
    except discord.HTTPException:
        logger.exception("Не удалось отправить транскрипт в личные сообщения")
    if sent_to_log or sent_to_dm:
        destinations = []
        if sent_to_log:
            destinations.append("канал логов")
        if sent_to_dm:
            destinations.append("личные сообщения")
        await interaction.followup.send(f"Транскрипт отправлен: {', '.join(destinations)}.", ephemeral=True)
    else:
        await interaction.followup.send("Не удалось доставить транскрипт. Проверьте доступность канала логов и личных сообщений.", ephemeral=True)
