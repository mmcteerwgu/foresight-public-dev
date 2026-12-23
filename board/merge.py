"""How a refresh changes the board. Only works out the changes: Store makes them, in one transaction."""
from dataclasses import dataclass, field

from errors import Invalid
from update_file import Ticket, Update

MAX_PROPOSALS = 2  # for each goal or project
NEVER_CARDS = ("Story", "Epic")
# What Jira supplies -> the edit that makes it the owner's
SUPPLIED = {
    "title": "title", "due": "due", "waitingOn": "waitingOn", "storyKey": "storyTitle",
    "storyTitle": "storyTitle", "epicKey": "epicTitle", "epicTitle": "epicTitle",
}


@dataclass
class Changes:
    refresh: dict  # what the page says about the refresh
    new_tasks: list[dict] = field(default_factory=list)
    edits: dict[int, dict] = field(default_factory=dict)  # task id -> changed fields
    moves: dict[int, int] = field(default_factory=dict)  # task id -> column id
    notices: list[str] = field(default_factory=list)
    proposals: list[tuple[str, str]] = field(default_factory=list)  # bucket id and text


def decide(board: dict, update: Update) -> Changes:
    ran = update.started.isoformat()
    if update.error:
        # Nothing is known, so every card and count stays as the last good refresh left it.
        return Changes({**board["refresh"], "ran": ran, "error": update.error}, proposals=_proposals(board, update))
    changes = Changes({}, proposals=_proposals(board, update))
    cards = {task["jiraKey"]: task for task in board["tasks"] if task["jiraKey"]}
    unplaced = 0
    for ticket in update.tickets:
        if ticket.type in NEVER_CARDS:
            continue
        if ticket.key in cards:
            _update_card(changes, board, cards[ticket.key], _from_ticket(ticket), ran)
        elif ticket.status != "done":
            bucket = _bucket_for(board, ticket.key)
            if bucket is None:
                unplaced += 1
            else:
                changes.new_tasks.append(_new_task(board, bucket, ticket))
    for key, state in update.checked.items():
        if key in cards:
            _update_card(changes, board, cards[key], {**_known(cards[key]), "state": state}, ran)
    changes.refresh = {
        **board["refresh"], "ran": ran, "good": ran, "error": None, "storiesLeftOut": _stories_left_out(update, cards, changes),
        "unplaced": unplaced, "unchecked": _unchecked(update, cards)}
    return changes


def supplied_by_jira(from_jira: dict, owner_set: list[str]) -> dict:
    """The fields a card takes from Jira, leaving out those the owner has set."""
    return {name: from_jira[name] for name, edit in SUPPLIED.items() if edit not in owner_set}


def column_for(from_jira: dict, columns: list[dict]) -> dict:
    """The column Jira's view of a ticket belongs in, or the next best if the board has none of that kind."""
    by_status = ["doing", "next"] if from_jira["status"] == "indeterminate" else ["next"]
    if from_jira["state"] == "closed":
        wanted = ["done"]
    elif from_jira["waitingOn"]:
        wanted = ["waiting", *by_status]
    else:
        wanted = by_status
    for category in wanted:
        for column in columns:
            if column["category"] == category:
                return column
    raise Invalid(f"The board needs a column for {wanted[-1]} tasks.")


def _from_ticket(ticket: Ticket) -> dict:
    story, epic = ticket.story or (None, None), ticket.epic or (None, None)
    return {
        "title": ticket.summary, "due": ticket.due, "waitingOn": ticket.waiting_on,
        "storyKey": story[0], "storyTitle": story[1], "epicKey": epic[0], "epicTitle": epic[1],
        "status": ticket.status, "state": "closed" if ticket.status == "done" else "open"}


def _known(card):
    """What Jira last said about a card. One that no refresh has seen yet is taken as it stands."""
    return card["fromJira"] or {**{name: card[name] for name in SUPPLIED}, "status": "new", "state": "open"}


def _new_task(board, bucket, ticket):
    from_jira = _from_ticket(ticket)
    return {**supplied_by_jira(from_jira, []), "bucketId": bucket["id"], "source": "jira", "jiraKey": ticket.key,
            "columnId": column_for(from_jira, board["columns"])["id"], "fromJira": from_jira}


def _bucket_for(board, key):
    """The first goal or project that takes this ticket's Jira project, or else the first that takes the rest."""
    takers = [bucket for bucket in board["buckets"] if bucket["tasksIn"] == "jira" and not bucket["archived"]]
    for scope in (key.rsplit("-", 1)[0], None):
        for bucket in takers:
            if bucket["jiraScope"] == scope:
                return bucket
    return None


def _update_card(changes, board, card, from_jira, ran):
    edit = changes.edits[card["id"]] = {"fromJira": from_jira}
    if card["archived"]:
        return
    edit.update(supplied_by_jira(from_jira, card["ownerSet"]))
    was, state = _known(card)["state"], from_jira["state"]
    if state == "closed":
        if was != "closed":
            _close(changes, board, card, edit, from_jira, ran)
        return
    if state != "open":
        return
    target = _open_column(board, card, from_jira, reopened=was == "closed")
    if was == "closed":
        edit["closedMove"] = None
    if target is None or target["category"] == _column(board, card["columnId"])["category"]:
        return
    if next(bucket for bucket in board["buckets"] if bucket["id"] == card["bucketId"])["archived"]:
        if was == "closed":
            changes.notices.append(
                f"{card['jiraKey']} was reopened in Jira, but its goal or project is archived.")
        return
    changes.moves[card["id"]] = target["id"]


def _close(changes, board, card, edit, from_jira, ran):
    if _column(board, card["columnId"])["category"] != "done":
        edit["closedMove"] = {"from": card["columnId"], "at": ran}
        changes.moves[card["id"]] = column_for(from_jira, board["columns"])["id"]


def _open_column(board, card, from_jira, reopened):
    """Where an open ticket's card belongs, or None to leave it where the owner put it."""
    if "column" not in card["ownerSet"]:
        return column_for(from_jira, board["columns"])
    if reopened and _column(board, card["columnId"])["category"] == "done":
        # Work that is open again can't stay in Done, where it would drop off the board unseen.
        old = card["closedMove"] and _column(board, card["closedMove"]["from"])
        return old or column_for(from_jira, board["columns"])
    return None


def _column(board, id):
    return next((column for column in board["columns"] if column["id"] == id), None)


def _proposals(board, update):
    """The proposals worth asking about, whatever the run was told: few, new, and only where nothing is going on."""
    done = {column["id"] for column in board["columns"] if column["category"] == "done"}
    busy = {task["bucketId"] for task in board["tasks"] if not task["archived"] and task["columnId"] not in done}
    busy |= {one["bucketId"] for one in board["proposals"] if one["state"] == "waiting"}
    quiet = {bucket["id"] for bucket in board["buckets"] if bucket["tasksIn"] == "claude"
             and not bucket["archived"] and bucket["status"] != "done"} - busy
    seen = {(one["bucketId"], one["text"].casefold()) for one in board["proposals"]}
    kept = []
    for bucket_id, text in update.proposals:
        name = (bucket_id, text.casefold())
        if bucket_id in quiet and name not in seen and sum(id == bucket_id for id, _ in kept) < MAX_PROPOSALS:
            seen.add(name)
            kept.append((bucket_id, text))
    return kept


def _stories_left_out(update, cards, changes):
    shown = {task["storyKey"] for task in changes.new_tasks}
    for card in cards.values():
        if not card["archived"]:
            shown.add((changes.edits.get(card["id"], {}).get("fromJira") or _known(card))["storyKey"])
    return sum(ticket.type == "Story" and ticket.status != "done" and ticket.key not in shown
               for ticket in update.tickets)


def _unchecked(update, cards):
    """Open cards the run said nothing about, so the page can admit it doesn't know."""
    heard_of = {ticket.key for ticket in update.tickets} | update.checked.keys()
    return sum(not card["archived"] and key not in heard_of and _known(card)["state"] != "closed"
               for key, card in cards.items())
