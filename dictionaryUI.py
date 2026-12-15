import discord
from dictionary import list_dictionary_entries, claim_acronym, unclaim_acronym
from dictionary_query import BOOLEAN_SYNTAX, DICTIONARY_TIMEZONE, TIME_GROUPS, format_group_key

PAGE_SIZE = 10
MAX_DESCRIPTION_LENGTH = 4096


def build_dict_help_embed():
    embed = discord.Embed(
        title="Dictionary Help",
        color=discord.Color.teal(),
        description=(
            "`dict .` · Browse all entries\n"
            "`dict find [filters]` · Show matching entries\n"
            "`dict count [filters]` · Count matches or group them with `by:`"
        ),
    )
    embed.add_field(
        name="Filters",
        value=(
            '`acro:GG` matches a code. `phrase:"good game"` matches literal text.\n'
            "Use `owner:me`, `owner:unclaimed`, `owner:123`, or `owner:` followed by a Discord mention.\n"
            "Dates use `since:YYYY-MM-DD` (inclusive) and `before:YYYY-MM-DD` (exclusive) in Vancouver time."
        ),
        inline=False,
    )
    embed.add_field(
        name="Combine filters",
        value=(
            "Different fields combine with `AND`.\n"
            f"{BOOLEAN_SYNTAX}\n"
            "```\ndict count acro:GG OR acro:HF by:acro\n```"
        ),
        inline=False,
    )
    embed.add_field(
        name="Wildcards",
        value=(
            "In `acro:` and `phrase:` patterns, `%` matches zero or more characters and `.` matches one letter.\n"
            "`phrase:%hh%` finds `hh` anywhere, `phrase:hh%` matches the start, and `phrase:.hh.` finds a four-letter word like `ahha`.\n"
            'Quote escaped wildcards for literal searches, as in `phrase:"100\\%"` or `phrase:"mr\\."`.'
        ),
        inline=False,
    )
    embed.add_field(
        name="Sort and group",
        value=(
            "**Find** uses `sort:acro` by default. Use `sort:newest` or `sort:oldest` for date order.\n"
            "**Count** groups by `by:acro`, `by:owner`, `by:day`, `by:week` (Monday start), or `by:month`. "
            "Time groups default to date order and other groups to highest count. "
            "Override with `sort:key`, `sort:count`, or `sort:count-asc`.\n"
            "`limit:N` caps entries or groups after sorting. `fill:zero` adds empty time buckets with both date bounds.\n"
            "```\ndict count since:2026-11-01 before:2026-12-01 by:day fill:zero\n```"
        ),
        inline=False,
    )
    embed.set_footer(text="Counts cover current entries. Ask CatGPT to find, count, or chart them.")
    return embed


def _dict_pages(entries):
    pages = [[]]
    page_length = 0
    for acro, phrase, author_id, created_at in entries:
        author = f"<@{author_id}>" if author_id else "*(unclaimed)*"
        date = "*Creation date unknown*"
        if created_at is not None:
            local_time = created_at.astimezone(DICTIONARY_TIMEZONE)
            date = f"{local_time:%b} {local_time.day} {local_time:%Y} {local_time.hour}:{local_time:%M}"
        suffix = f" | {author} : {date}"
        label = f"**{acro}** -> {phrase}"
        label_limit = MAX_DESCRIPTION_LENGTH - len(suffix)
        if len(label) > label_limit:
            label = label[:label_limit - 1] + "…"
        line = label + suffix

        if len(pages[-1]) == PAGE_SIZE or page_length + len(line) > MAX_DESCRIPTION_LENGTH:
            pages.append([])
            page_length = 0
        pages[-1].append(line)
        page_length += len(line) + 1
    return pages


def build_dict_embed(guild_id, page, entries):
    total = len(entries)
    pages = _dict_pages(entries)
    total_pages = len(pages)
    page = max(0, min(page, total_pages - 1))

    embed = discord.Embed(title="Server Acronym Dictionary", color=discord.Color.teal())
    embed.description = "\n".join(pages[page]) if total else "No matching acronyms."

    embed.set_footer(text=f"Page {page + 1}/{total_pages} • {total} entr{'y' if total == 1 else 'ies'} • Vancouver time")
    return embed


class DictView(discord.ui.View):
    def __init__(self, guild_id, page=0, entries=None):
        super().__init__(timeout=600)
        self.guild_id = guild_id

        if entries is None:
            entries = list_dictionary_entries(guild_id)
        self.entries = entries

        total_pages = len(_dict_pages(self.entries))
        self.page = max(0, min(page, total_pages - 1))
        self.total_pages = total_pages

        self.prev_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_page = self.page - 1
        embed = build_dict_embed(self.guild_id, new_page, self.entries)
        view = DictView(self.guild_id, page=new_page, entries=self.entries)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_page = self.page + 1
        embed = build_dict_embed(self.guild_id, new_page, self.entries)
        view = DictView(self.guild_id, page=new_page, entries=self.entries)
        await interaction.response.edit_message(embed=embed, view=view)


class DictionaryCountView(discord.ui.View):
    def __init__(self, result, page=0):
        super().__init__(timeout=600)
        self.result = result
        self.total_pages = max(1, (len(result.groups) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page = max(0, min(page, self.total_pages - 1))
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page == self.total_pages - 1

    def build_embed(self):
        group_by = self.result.query.group_by
        start = self.page * PAGE_SIZE
        lines = []
        for key, count in self.result.groups[start:start + PAGE_SIZE]:
            if group_by == "owner" and key is not None and key.isdecimal():
                label = f"<@{key}>"
            else:
                label = discord.utils.escape_markdown(format_group_key(key, group_by))[:130]
            lines.append(f"{label} | **{count:,}**")
        title = f"Dictionary counts by {group_by}"
        description = "\n".join(lines) or "No matching groups."
        embed = discord.Embed(title=title, description=description, color=discord.Color.teal())
        footer = f"Page {self.page + 1}/{self.total_pages} • {self.result.total:,} matching entries"
        if group_by in TIME_GROUPS:
            footer += " • Vancouver time"
        embed.set_footer(text=footer)
        return embed

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = DictionaryCountView(self.result, self.page - 1)
        await interaction.response.edit_message(embed=view.build_embed(), view=view)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = DictionaryCountView(self.result, self.page + 1)
        await interaction.response.edit_message(embed=view.build_embed(), view=view)


class ClaimSelectView(discord.ui.View):
    def __init__(self, guild_id, acronym_str, phrases, target_user_id, claimer_id):
        super().__init__(timeout=60)
        self.guild_id = guild_id
        self.acronym_str = acronym_str.upper()
        self.target_user_id = target_user_id
        self.claimer_id = claimer_id

        options = [discord.SelectOption(label=p[:100], value=p[:100]) for p in phrases[:25]]
        select = discord.ui.Select(
            placeholder=f"Which '{self.acronym_str}' phrase?",
            options=options,
        )
        select.callback = self.on_select
        self.add_item(select)

    async def on_select(self, interaction: discord.Interaction):
        if interaction.user.id != self.claimer_id:
            await interaction.response.send_message("This isn't your claim prompt.", ephemeral=True)
            return
        phrase = interaction.data['values'][0]
        try:
            target_member = interaction.guild.get_member(self.target_user_id)
            display_name = target_member.display_name if target_member else None
            claim_acronym(self.guild_id, self.acronym_str, self.target_user_id, phrase=phrase, display_name=display_name)
            if self.target_user_id == self.claimer_id:
                await interaction.response.edit_message(content=f"✅ Claimed **{self.acronym_str}** → {phrase}.", view=None)
            else:
                await interaction.response.edit_message(content=f"✅ Claimed **{self.acronym_str}** → {phrase} for <@{self.target_user_id}>.", view=None)
        except ValueError as e:
            await interaction.response.edit_message(content=str(e), view=None)


class UnclaimSelectView(discord.ui.View):
    def __init__(self, guild_id, acronym_str, phrases, target_user_id, claimer_id):
        super().__init__(timeout=60)
        self.guild_id = guild_id
        self.acronym_str = acronym_str.upper()
        self.target_user_id = target_user_id
        self.claimer_id = claimer_id

        options = [discord.SelectOption(label=p[:100], value=p[:100]) for p in phrases[:25]]
        select = discord.ui.Select(
            placeholder=f"Which '{self.acronym_str}' phrase?",
            options=options,
        )
        select.callback = self.on_select
        self.add_item(select)

    async def on_select(self, interaction: discord.Interaction):
        if interaction.user.id != self.claimer_id:
            await interaction.response.send_message("This isn't your unclaim prompt.", ephemeral=True)
            return
        phrase = interaction.data['values'][0]
        try:
            unclaim_acronym(self.guild_id, self.acronym_str, self.target_user_id, phrase=phrase)
            if self.target_user_id == self.claimer_id:
                await interaction.response.edit_message(content=f"✅ **{self.acronym_str}** → {phrase} has been unclaimed.", view=None)
            else:
                await interaction.response.edit_message(content=f"✅ Removed claim on **{self.acronym_str}** → {phrase} from <@{self.target_user_id}>.", view=None)
        except ValueError as e:
            await interaction.response.edit_message(content=str(e), view=None)
