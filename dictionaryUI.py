import discord
from dictionary import list_dictionary_entries, claim_acronym, unclaim_acronym
from dictionary_query import DICTIONARY_TIMEZONE, TIME_GROUPS, format_group_key
from db import get_contributor_names, upsert_contributor

PAGE_SIZE = 10
MAX_DESCRIPTION_LENGTH = 4096


def _filter_by_author(entries, author_id):
    author_id = str(author_id)
    return [entry for entry in entries if str(entry[2]) == author_id]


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


def build_dict_embed(guild_id, page, entries, search_owner=None):
    total = len(entries)
    pages = _dict_pages(entries)
    total_pages = len(pages)
    page = max(0, min(page, total_pages - 1))

    title = "Server Acronym Dictionary"
    if search_owner:
        title += f" — owner: {search_owner}"

    embed = discord.Embed(title=title, color=discord.Color.teal())

    if not total:
        embed.description = (
            f"No acronyms owned by **{search_owner}**."
            if search_owner
            else "No matching acronyms."
        )
    else:
        embed.description = "\n".join(pages[page])

    embed.set_footer(text=f"Page {page + 1}/{total_pages} • {total} entr{'y' if total == 1 else 'ies'} • Vancouver time")
    return embed


class OwnerSelectView(discord.ui.View):
    def __init__(self, guild_id, original_message, owners, entries):
        super().__init__(timeout=120)
        self.guild_id = guild_id
        self.original_message = original_message
        self.owners = owners
        self.entries = entries
        self.page = 0
        self.total_pages = max(1, (len(owners) + 24) // 25)

        self.owner_select = discord.ui.Select(placeholder="Choose an owner", options=[])
        self.owner_select.callback = self.on_select
        self.add_item(self.owner_select)
        self._update_owner_options()

    def _update_owner_options(self):
        start = self.page * 25
        self.owner_select.options = [
            discord.SelectOption(label=display_name[:100], value=str(user_id))
            for user_id, display_name in self.owners[start:start + 25]
        ]
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    async def on_select(self, interaction: discord.Interaction):
        owner_id = int(interaction.data['values'][0])
        owner_name = next(name for user_id, name in self.owners if user_id == owner_id)
        entries = _filter_by_author(self.entries, owner_id)
        embed = build_dict_embed(self.guild_id, 0, entries, search_owner=owner_name)
        view = DictView(self.guild_id, entries=entries, search_owner=owner_name, owner_entries=self.entries)
        await interaction.response.defer()
        await self.original_message.edit(embed=embed, view=view)

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self._update_owner_options()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self._update_owner_options()
        await interaction.response.edit_message(view=self)


class DictView(discord.ui.View):
    def __init__(self, guild_id, page=0, entries=None, search_owner=None, owner_entries=None):
        super().__init__(timeout=600)
        self.guild_id = guild_id
        self.search_owner = search_owner

        if entries is None:
            entries = list_dictionary_entries(guild_id)
        self.entries = entries
        self.owner_entries = entries if owner_entries is None else owner_entries

        total_pages = len(_dict_pages(self.entries))
        self.page = max(0, min(page, total_pages - 1))
        self.total_pages = total_pages

        self.prev_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    @discord.ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_page = self.page - 1
        embed = build_dict_embed(self.guild_id, new_page, self.entries, self.search_owner)
        view = DictView(self.guild_id, page=new_page, entries=self.entries, search_owner=self.search_owner, owner_entries=self.owner_entries)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Next ▶", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_page = self.page + 1
        embed = build_dict_embed(self.guild_id, new_page, self.entries, self.search_owner)
        view = DictView(self.guild_id, page=new_page, entries=self.entries, search_owner=self.search_owner, owner_entries=self.owner_entries)
        await interaction.response.edit_message(embed=embed, view=view)

    @discord.ui.button(label="Owner", style=discord.ButtonStyle.primary, row=1)
    async def owner_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        owner_ids = {str(author_id) for _, _, author_id, _ in self.owner_entries if author_id}
        if not owner_ids:
            await interaction.followup.send("No owners in these dictionary results.", ephemeral=True)
            return

        cached_names = get_contributor_names(str(self.guild_id))
        owners = []
        for owner_id in owner_ids:
            display_name = cached_names.get(owner_id)
            if display_name is None:
                member = interaction.guild.get_member(int(owner_id))
                if member is None:
                    try:
                        member = await interaction.guild.fetch_member(int(owner_id))
                    except (discord.NotFound, discord.HTTPException, ValueError):
                        member = None
                display_name = member.display_name if member else f"Unknown user ({owner_id})"
                if member:
                    upsert_contributor(self.guild_id, owner_id, display_name)
            owners.append((int(owner_id), display_name))
        owners.sort(key=lambda owner: owner[1].lower())
        await interaction.followup.send(
            "Choose an owner from these dictionary results.",
            view=OwnerSelectView(self.guild_id, interaction.message, owners, self.owner_entries),
            ephemeral=True,
        )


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
