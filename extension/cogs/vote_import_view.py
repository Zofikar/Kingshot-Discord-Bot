"""Private staged review for screenshot ballots."""

import json

import discord

from ..vote_import import resolve_ballots


STAGES = ("Voter IDs", "Alliance representatives", "Vote choices", "Approve import")
CHOICES = ("YES", "NO", "ABSTAINED")


class RowEdit(discord.ui.Modal):
    value = discord.ui.TextInput(label="Correction", max_length=50)

    def __init__(self, review):
        super().__init__(title=STAGES[review.stage])
        self.review = review
        self.snapshot = (review.stage, review.index, review.revision)
        row = review.rows[review.index]
        self.value.label, self.value.default = (
            ("Governor ID, or skip", row.player_id or ""),
            ("Alliance ID; add * to make preferred", (row.alliance or "") + (
                "*" if row.alliance and review.preferred.get(row.alliance) == row.player_id else "")),
            ("Option number (1, 2 or 3)", str(CHOICES.index(row.choice) + 1)),
        )[review.stage]

    async def on_submit(self, interaction):
        review = self.review
        if not await review.interaction_check(interaction):
            return
        if self.snapshot != (review.stage, review.index, review.revision):
            await interaction.response.send_message("Review changed; reopen the editor.", ephemeral=True)
            return
        try:
            review.correct(str(self.value).strip())
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await review.refresh(interaction)


class VoteImportView(discord.ui.View):
    def __init__(self, cog, vote, actor, kingdom, rows, candidates, warnings):
        super().__init__(timeout=600)
        self.cog, self.vote, self.actor, self.kingdom = cog, vote, actor, kingdom
        self.rows, self.candidates, self.warnings = rows, candidates, warnings
        self.seats = {str(r["aid"]): r["abbr"] for r in json.loads(vote["electorate"])}
        self.remembered, self.preferred = cog.store.import_preferences(vote["guild_id"], kingdom)
        self.stage = self.index = self.revision = 0
        self.busy = False
        for row in rows:
            self.restore_alliance(row)

    def restore_alliance(self, row):
        aid = self.remembered.get(row.player_id)
        row.alliance = aid if aid in self.seats else None

    async def interaction_check(self, interaction):
        try:
            if interaction.user.id != self.actor or interaction.guild_id != self.vote["guild_id"]:
                raise ValueError("This review belongs to another administrator.")
            self.cog.require_admin(interaction)
            if self.busy or self.is_finished():
                raise ValueError("This review is no longer editable.")
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return False
        return True

    def correct(self, value):
        row = self.rows[self.index]
        if self.stage == 0:
            if value.casefold() == "skip":
                row.excluded = True
            elif value.isascii() and value.isdecimal() and 0 < int(value) < 2**63:
                row.player_id, row.excluded = str(int(value)), False
                self.restore_alliance(row)
            else:
                raise ValueError("Enter a positive governor ID or 'skip'.")
        elif self.stage == 1:
            aid = value.removesuffix("*").strip()
            if aid not in self.seats or row.excluded or not row.player_id:
                raise ValueError("Select an included voter and an eligible alliance ID.")
            if row.alliance != aid and self.preferred.get(row.alliance) == row.player_id:
                self.preferred.pop(row.alliance, None)
            row.alliance = aid
            if value.endswith("*"):
                self.preferred[aid] = row.player_id
            elif self.preferred.get(aid) == row.player_id:
                self.preferred.pop(aid)
        elif self.stage == 2:
            if value not in ("1", "2", "3"):
                raise ValueError("Enter option 1, 2, or 3.")
            row.choice = CHOICES[int(value) - 1]

    def proposal(self):
        answers, errors = resolve_ballots(self.rows, self.seats, CHOICES, self.preferred)
        if errors:
            return [], errors
        groups = {}
        for row in self.rows:
            if not row.excluded:
                groups.setdefault(row.alliance, set()).add(row.player_id)
        return [(int(aid), answer, int(next(iter(groups[aid])) if len(groups[aid]) == 1
                                       else self.preferred[aid])) for aid, answer in answers.items()], []

    def render(self):
        row = self.rows[self.index]
        self.edit_row.disabled = self.stage == 3 or (self.stage != 0 and row.excluded)
        self.advance.disabled = self.stage == 3
        self.back.disabled = self.stage == 0
        self.approve.disabled = self.stage != 3
        heading = f"**{self.stage + 1}/4 · {STAGES[self.stage]}** — vote #{self.vote['id']}"
        if self.stage == 3:
            ballots, errors = self.proposal()
            if not ballots:
                return heading + "\n" + "\n".join(errors or ["No ballots to record."])[:1700]
            self.index %= len(ballots)
            aid, answer, fid = ballots[self.index]
            return (f"{heading}\nBallot {self.index + 1}/{len(ballots)}: "
                    f"{discord.utils.escape_markdown(self.seats[str(aid)])} · ID `{fid}` · "
                    f"{self.cog.answer_label(self.vote, answer)}\n"
                    "Approval saves all reviewed ballots and replaces any existing ballots for these alliances. "
                    "It does not conclude the council vote.")
        name = discord.utils.escape_markdown(row.detected_name[:100]) or "(unreadable)"
        text = f"{heading}\nRow {self.index + 1}/{len(self.rows)}: {name}"
        if row.excluded:
            return text + " — excluded"
        text += f"\nGovernor ID: `{row.player_id or 'unresolved'}`"
        if self.stage == 0:
            ids = ", ".join(c.governor_id for c in self.candidates.get(self.index + 1, ())[:12])
            return text + f"\nRoster candidates: {ids or 'none'}\n" + "\n".join(self.warnings)[:900]
        text += f"\nAlliance ID: `{row.alliance or 'unassigned'}`"
        if self.stage == 1:
            if row.alliance and self.preferred.get(row.alliance) == row.player_id:
                text += " (preferred)"
            seats = ", ".join(f"{tag}={aid}" for aid, tag in self.seats.items())
            return text + "\nAdd `*` after an alliance ID to select this voter when several represent it.\n" + seats[:1400]
        options = " · ".join(f"{i}: {self.cog.answer_label(self.vote, a)}" for i, a in enumerate(CHOICES, 1))
        return text + f"\nDetected/current option: {CHOICES.index(row.choice) + 1}\n{options[:1400]}"

    async def refresh(self, interaction):
        self.revision += 1
        await interaction.response.edit_message(content=self.render(), view=self,
                                                allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="Previous row", row=0)
    async def previous_row(self, interaction, button):
        count = len(self.proposal()[0]) if self.stage == 3 else len(self.rows)
        self.index = (self.index - 1) % max(count, 1)
        await self.refresh(interaction)

    @discord.ui.button(label="Next row", row=0)
    async def next_row(self, interaction, button):
        count = len(self.proposal()[0]) if self.stage == 3 else len(self.rows)
        self.index = (self.index + 1) % max(count, 1)
        await self.refresh(interaction)

    @discord.ui.button(label="Correct row", row=0)
    async def edit_row(self, interaction, button):
        await interaction.response.send_modal(RowEdit(self))

    @discord.ui.button(label="Back", row=1)
    async def back(self, interaction, button):
        self.stage, self.index = self.stage - 1, 0
        await self.refresh(interaction)

    @discord.ui.button(label="Next step", style=discord.ButtonStyle.primary, row=1)
    async def advance(self, interaction, button):
        for i, row in enumerate(self.rows):
            if not row.excluded and ((self.stage == 0 and not row.player_id) or
                                     (self.stage == 1 and not row.alliance)):
                self.index = i
                await self.refresh(interaction)
                return
        self.stage, self.index = self.stage + 1, 0
        await self.refresh(interaction)

    @discord.ui.button(label="Approve ballots", style=discord.ButtonStyle.success, row=1)
    async def approve(self, interaction, button):
        ballots, errors = self.proposal()
        if self.stage != 3 or errors or not ballots:
            await interaction.response.send_message("Resolve the review errors before approving.", ephemeral=True)
            return
        self.busy = True
        try:
            await interaction.response.defer()
            assignments = {r.player_id: r.alliance for r in self.rows if not r.excluded}
            preferred = {aid: fid for aid, fid in self.preferred.items() if assignments.get(fid) == aid}
            async with self.cog.lock:
                self.cog.require_admin(interaction)
                self.cog.vote_for(interaction, self.vote["id"])
                self.cog.store.cast_import(self.vote["id"], ballots, self.actor,
                                           preferences=(assignments, preferred), kingdom=self.kingdom)
            self.stop()
            await interaction.edit_original_response(content=f"Recorded {len(ballots)} alliance ballot(s).", view=None)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        finally:
            self.busy = False