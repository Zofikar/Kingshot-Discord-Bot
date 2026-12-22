"""Review model for importing in-game votes without writing ballots."""

from dataclasses import dataclass
import json
import re
import unicodedata
from typing import Collection, Mapping, Sequence


@dataclass
class ImportRow:
    detected_name: str
    choice: str
    player_id: str | None = None
    alliance: str | None = None
    excluded: bool = False


@dataclass(frozen=True)
class VoterCandidate:
    governor_id: str
    name: str


def _voter_name_key(name: str) -> str:
    return "".join(unicodedata.normalize("NFC", name).casefold().split())


async def identify_voters_for_vote(
    rows: Sequence[ImportRow], kingdom: int, vote: Mapping,
) -> tuple[dict[int, tuple[VoterCandidate, ...]], list[str]]:
    """Use the selected vote's frozen NAP electorate, not the current ranking."""
    electorate = json.loads(vote["electorate"])
    tags = [seat.get("abbr") for seat in electorate]
    if any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        return {}, ["A NAP seat is missing its alliance tag; voter lookup skipped."]
    return await _identify_voters(rows, kingdom, tags)


async def _identify_voters(
    rows: Sequence[ImportRow], kingdom: int, roster_tags: Sequence[str],
) -> tuple[dict[int, tuple[VoterCandidate, ...]], list[str]]:
    """Fill unique governor IDs and return candidates by 1-based review row.

    Search only the supplied kingdom's rosters; roster membership does not
    decide which alliance the voter represents. Preserve manual IDs.
    """
    from extension.providers.mightpulse import fetch_alliance_roster

    pending = [(i, row) for i, row in enumerate(rows, 1) if not row.excluded and not row.player_id]
    if not pending:
        return {}, []
    tags = tuple(dict.fromkeys(roster_tags))
    if not tags:
        return {}, ["No alliance rosters selected for voter lookup."]

    by_name: dict[str, dict[str, VoterCandidate]] = {}
    failed = []
    for tag in tags:
        members = await fetch_alliance_roster(kingdom, tag)
        if members is None:
            failed.append(tag)
            continue
        for member in members:
            if not isinstance(member, dict):
                continue
            if member.get("kid") is not None and str(member["kid"]) != str(kingdom):
                continue
            gid = str(member.get("governor_id") or member.get("fid") or "")
            name = member.get("nick_name")
            if not re.fullmatch(r"[1-9][0-9]*", gid) or not isinstance(name, str):
                continue
            key = _voter_name_key(name)
            if key:
                by_name.setdefault(key, {})[gid] = VoterCandidate(gid, name)

    candidates = {}
    for i, row in pending:
        matches = tuple(by_name.get(_voter_name_key(row.detected_name), {}).values())
        candidates[i] = matches
        if len(matches) == 1 and not failed:
            row.player_id = matches[0].governor_id
    warnings = [f"Could not load roster {tag}; automatic ID assignment skipped." for tag in failed]
    return candidates, warnings


def read_voter_cards(result, choices: Sequence[str]) -> list[ImportRow]:
    """Convert RapidOCR output into draft rows. Choices are in in-game order."""
    if result.txts is None or result.boxes is None:
        raise ValueError("No text detected in the screenshot.")
    texts = list(result.txts)
    normalized = [re.sub(r"\s+", "", text.casefold()) for text in texts]
    if "groupvote" in normalized or "nomemberhasselectedthisoptionyet." in normalized:
        return []
    if "votedmembers" not in normalized:
        raise ValueError("Expected a Voted Members screenshot.")

    headers = [re.search(r"selected\s+option\s+(\d+)", text, re.I) for text in texts]
    indices = [i for i, match in enumerate(headers) if match]
    if len(indices) != 1:
        raise ValueError("Could not read which option the voter list belongs to.")
    header = indices[0]
    option = int(headers[header].group(1))
    if not 1 <= option <= len(choices):
        raise ValueError(f"Option {option} has no corresponding council choice.")

    # Each card has a name above a compact power value. Anchor on the power
    # line so OCR fragments below the cards cannot become extra voters.
    def center(box):
        return tuple(sum(float(point[axis]) for point in box) / 4 for axis in (0, 1))

    boxes = list(result.boxes)
    scale = max(float(point[1]) for point in boxes[header]) - min(
        float(point[1]) for point in boxes[header]
    )
    centered = [center(box) for box in boxes]
    header_y = centered[header][1]
    power_pattern = re.compile(r"\d+(?:[.,]\d+)?\s*[KMBT]", re.I)
    cards = []
    for i, (x, y) in enumerate(centered):
        if y <= header_y or not power_pattern.fullmatch(texts[i].strip()):
            continue
        candidates = [
            (y - ny, abs(x - nx), j)
            for j, (nx, ny) in enumerate(centered)
            if header_y < ny and 0.9 * scale < y - ny < 3.2 * scale
            and abs(x - nx) < 6 * scale
            and not power_pattern.fullmatch(texts[j].strip())
        ]
        name = texts[min(candidates)[2]].strip() if candidates else ""
        cards.append((y, x, ImportRow(name, choices[option - 1])))
    if not cards:
        raise ValueError("No voter cards detected; check this screenshot manually.")
    return [row for _, _, row in sorted(cards, key=lambda card: card[:2])]


def resolve_ballots(
    rows: Sequence[ImportRow],
    eligible_alliances: Collection[str],
    valid_choices: Collection[str],
    preferred_players: Mapping[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Return proposed ballots and blocking errors; never persist either.

    Preferences are keyed by represented alliance, with stable player IDs as
    values. A preference cannot resolve contradictory choices for one player.
    """
    by_alliance: dict[str, dict[str, str]] = {}
    by_player: dict[str, tuple[str, str]] = {}
    errors: list[str] = []
    for index, row in enumerate(rows, start=1):
        if row.excluded:
            continue
        if not row.player_id or not row.alliance or row.alliance not in eligible_alliances:
            errors.append(f"Row {index}: select a player and an eligible alliance.")
            continue
        if row.choice not in valid_choices:
            errors.append(f"Row {index}: select a valid vote choice.")
            continue
        assignment = (row.alliance, row.choice)
        previous = by_player.setdefault(row.player_id, assignment)
        if previous != assignment:
            errors.append(f"Row {index}: this player has conflicting entries.")
            continue
        by_alliance.setdefault(row.alliance, {})[row.player_id] = row.choice

    ballots = {}
    for alliance, votes in by_alliance.items():
        if len(votes) == 1:
            ballots[alliance] = next(iter(votes.values()))
        elif (preferred := preferred_players.get(alliance)) in votes:
            ballots[alliance] = votes[preferred]
        else:
            errors.append(f"{alliance}: choose which player's vote counts.")
    return ({} if errors else ballots), errors