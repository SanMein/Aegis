from __future__ import annotations

import discord

from .config import DEFAULT_THUMBNAIL


def build_v2_container(
    title: str,
    body: str = "",
    *,
    accent_color: int = 0x9B59B6,
    thumbnail: str | None = DEFAULT_THUMBNAIL,
    rows: list[list[discord.ui.Item]] | None = None,
) -> discord.ui.Container:
    container = discord.ui.Container(accent_color=discord.Colour(accent_color))
    text = f"# {title}\n\n{body.strip()}".strip()
    if len(text) > 4000:
        raise ValueError("Текст сообщения Components V2 превышает 4000 символов.")
    display = discord.ui.TextDisplay(text or "\u200b")
    if thumbnail:
        container.add_item(discord.ui.Section(display, accessory=discord.ui.Thumbnail(thumbnail)))
    else:
        container.add_item(display)
    for row in rows or []:
        container.add_item(discord.ui.ActionRow(*row))
    return container


def build_v2_view(
    title: str,
    body: str = "",
    *,
    accent_color: int = 0x9B59B6,
    thumbnail: str | None = DEFAULT_THUMBNAIL,
    rows: list[list[discord.ui.Item]] | None = None,
    timeout: float | None = None,
) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=timeout)
    view.add_item(
        build_v2_container(
            title,
            body,
            accent_color=accent_color,
            thumbnail=thumbnail,
            rows=rows,
        )
    )
    return view


class RoutedButton(discord.ui.Button):
    def __init__(self, callback, **kwargs):
        super().__init__(**kwargs)
        self._handler = callback

    async def callback(self, interaction: discord.Interaction) -> None:
        await self._handler(interaction)


class RoutedSelect(discord.ui.Select):
    def __init__(self, callback, **kwargs):
        super().__init__(**kwargs)
        self._handler = callback

    async def callback(self, interaction: discord.Interaction) -> None:
        await self._handler(interaction)
