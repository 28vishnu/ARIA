"""Telegram-facing memory dialogue (deterministic): remember / list / forget / correct / export / yes-no.

Inferred facts are only ever PROPOSED ("Save this? yes/no"); explicit "remember X" saves directly,
except secrets (never stored) and sensitive details (only after confirmation).
"""
from __future__ import annotations

import re

from brain.memory.sensitive import classify
from brain.memory.user_memory import AddResult, UserMemory

_YES = re.compile(r"^\s*(yes|y|yeah|yep|yup|sure|ok|okay|save it|please do|do it|confirm)\W*$", re.I)
_NO = re.compile(r"^\s*(no|n|nope|nah|don'?t|do not|cancel|never mind|stop)\W*$", re.I)
_REMEMBER = re.compile(r"^\s*(?:please\s+)?(?:remember|memori[sz]e|save|note|keep in mind)(?:\s+that)?\s+(?!to\b)(.+)$", re.I | re.S)
_LIST = re.compile(r"\bwhat (?:do|did|have) you (?:remember(?:ed)?|know|saved|stored)(?: about me)?\b|"
                   r"\bshow (?:me )?(?:my )?(?:saved )?memor(?:y|ies)\b|\bwhat have you (?:remembered|saved|stored)\b", re.I)
_FORGET_ALL = re.compile(r"^\s*(?:please\s+)?(?:forget (?:everything|all(?: of it| about me)?)|delete (?:all|everything)(?: that you (?:know|remember))?(?: about me)?|"
                         r"erase (?:all )?(?:my )?memor(?:y|ies)|wipe (?:my )?memory)\W*$", re.I)
_FORGET = re.compile(r"^\s*(?:please\s+)?forget\s+(?:about\s+)?(.+?)\W*$", re.I)
_CORRECT = re.compile(r"^\s*(?:correct|update|change|fix)\s+(?:memory\s+)?(?:#?(\d+)|\"?(.+?)\"?)\s+(?:to|as|:)\s+(.+)$", re.I)

HELP = ("Memory commands:\n/memory: list what I remember about you\n/memory forget <number or words>\n"
        "/memory forget all\n/memory correct <number> <new text>\n/memory export\n"
        "Or just say: remember that I like green tea / forget green tea / what do you remember about me.\n"
        "/clear only clears this chat's context, not your saved memory.")

_PROPOSALS = [
    (re.compile(r"\bmy name is ([A-Za-z][\w'’ -]{1,40}?)(?:[.,!?]|$| and )", re.I), "Your name is {0}"),
    (re.compile(r"\bi live in ([\w ,.'’-]{2,40}?)(?:[.!?]|$)", re.I), "You live in {0}"),
    (re.compile(r"\bi(?:'m| am) from ([\w ,.'’-]{2,40}?)(?:[.!?]|$)", re.I), "You are from {0}"),
    (re.compile(r"\bi (?:work|am working) (as|at) ([\w ,.&'’-]{2,50}?)(?:[.!?]|$)", re.I), "You work {0} {1}"),
    (re.compile(r"\bi(?:'m| am) (?:studying|a student of) ([\w ,.&'’-]{2,50}?)(?:[.!?]|$)", re.I), "You study {0}"),
    (re.compile(r"\bmy favou?rite ([\w ]{2,25}?) is ([\w ,.'’-]{1,40}?)(?:[.!?]|$)", re.I), "Your favourite {0} is {1}"),
    (re.compile(r"\bi prefer ([\w ,.'’-]{3,60}?)(?:[.!?]|$)", re.I), "You prefer {0}"),
]


def _refusal(res: AddResult) -> str:
    return (f"I don't store {res.reason}. For your safety please don't share these with me; "
            "a password manager is the right place for them. I haven't saved anything.")


def _saved_msg(res: AddResult) -> str:
    return f"Saved: “{res.item.text}”. Say “forget {res.item.text[:20]}…” or send /memory to manage what I remember."


async def _after_add(mem: UserMemory, chat: str, text: str, res: AddResult, source: str) -> str:
    if res.status == "saved":
        return _saved_msg(res)
    if res.status == "duplicate":
        return "I already remember that."
    if res.status == "refused_secret":
        return _refusal(res)
    if res.status == "needs_sensitive_confirm":
        await mem.set_pending(chat, "save", text, sensitive=True, source=source)
        return (f"That looks like {res.reason} information. I only keep sensitive details if you confirm.\n"
                f"Save “{text}”? Reply yes or no.")
    if res.status in ("too_long", "full"):
        return f"I couldn't save that ({res.reason})."
    return "I couldn't save that."


def _numbered(items) -> str:
    return "\n".join(f"{i.seq}. {i.text}" + (" (sensitive)" if i.sensitive else "") for i in items)


async def _list(mem: UserMemory, chat: str) -> str:
    items = await mem.list(chat)
    if not items:
        return "I don't have anything saved about you yet. Tell me “remember that …” and I will."
    return ("Here is what I remember about you:\n" + _numbered(items) +
            "\n\nSay “forget <number>” to delete one, or /memory help.")


async def _forget(mem: UserMemory, chat: str, selector: str) -> str:
    gone = await mem.forget(chat, selector)
    if not gone:
        return "I couldn't find that in what I remember about you. Send /memory to see the list."
    return f"Forgot {len(gone)} item(s):\n" + "\n".join(f"- {g.text}" for g in gone)


async def _forget_all(mem: UserMemory, chat: str) -> str:
    n = len(await mem.list(chat))
    if n == 0:
        return "I have nothing saved about you, so there is nothing to forget."
    await mem.set_pending(chat, "forget_all", source="explicit")
    return f"This will permanently delete all {n} things I remember about you. Reply yes to confirm, or no to cancel."


async def _correct(mem: UserMemory, chat: str, selector: str, new_text: str) -> str:
    res = await mem.correct(chat, selector, new_text)
    if res.status == "saved":
        return f"Updated #{res.item.seq}: “{res.item.text}”."
    if res.status == "refused_secret":
        return _refusal(res)
    if res.status == "needs_sensitive_confirm":
        return (f"The new text looks like {res.reason} information. I only keep sensitive details if you ask me to "
                "remember them explicitly: say “remember …” and confirm.")
    return f"I couldn't correct that ({res.reason or 'invalid request'}). Send /memory to see the numbers."


async def slash(arg: str, chat: str, mem: UserMemory) -> str:
    arg = (arg or "").strip()
    low = arg.lower()
    if not arg or low in ("list", "show"):
        return await _list(mem, chat)
    if low == "help":
        return HELP
    if low == "export":
        return await mem.export(chat)
    if low in ("forget all", "forget everything", "clear", "wipe"):
        return await _forget_all(mem, chat)
    if low.startswith("forget "):
        return await _forget(mem, chat, arg[7:])
    m = re.match(r"correct\s+#?(\d+)\s+(.+)$", arg, re.I | re.S)
    if m:
        return await _correct(mem, chat, m.group(1), m.group(2))
    return HELP


async def handle(raw: str, chat: str, mem: UserMemory) -> str | None:
    """Pending yes/no first, then explicit memory commands. None = not a memory message."""
    pend = await mem.pending(chat)
    if pend is not None:
        if _YES.match(raw) or _NO.match(raw):
            accept = bool(_YES.match(raw))
            kind, res = await mem.resolve_pending(chat, accept)
            if not accept:
                return "OK, I won't save that." if kind == "save" else "OK, I've kept everything."
            if kind == "forget_all":
                return f"Done. I deleted {res} item(s). I no longer remember anything about you."
            return _saved_msg(res) if res.status == "saved" else await _after_add(mem, chat, "", res, "explicit")
    if _FORGET_ALL.match(raw):
        return await _forget_all(mem, chat)
    m = _CORRECT.match(raw)
    if m and "?" not in raw:
        return await _correct(mem, chat, m.group(1) or m.group(2), m.group(3))
    if _LIST.search(raw):
        return await _list(mem, chat)
    m = _FORGET.match(raw)
    if m and "?" not in raw:
        return await _forget(mem, chat, m.group(1))
    m = _REMEMBER.match(raw)
    if m and "?" not in raw:
        text = m.group(1).strip()
        res = await mem.add(chat, text, source="explicit")
        return await _after_add(mem, chat, text, res, "explicit")
    return None


async def maybe_propose(raw: str, chat: str, mem: UserMemory) -> str | None:
    """Offer to save a fact the user stated about themselves. Never saves without a yes."""
    if "?" in raw or len(raw) > 200:
        return None
    for rx, template in _PROPOSALS:
        m = rx.search(raw)
        if not m:
            continue
        sentence = template.format(*[g.strip(" ,.") for g in m.groups()])
        if classify(sentence).kind != "ok" or classify(raw).kind != "ok":
            return None           # never even propose sensitive or secret material
        await mem.set_pending(chat, "save", sentence, sensitive=False, source="inferred")
        return f"Should I remember that? “{sentence}”. Reply yes or no. I only save what you approve."
    return None


TYPED_HELP = ("Typed memory:\n/memory typed [kind]: list (kinds: preference, fact, project, episodic_summary, task, relationship_profile)\n"
              "/memory typed add <kind> <text>\n/memory typed view <id>\n/memory typed edit <id> <new text>\n"
              "/memory typed forget <id>\n/memory typed export\n/memory consolidate")
_TYPED_WORDS = ("typed", "consolidate")


def is_typed_command(arg: str) -> bool:
    first = (arg or "").strip().split(" ", 1)[0].lower()
    return first in _TYPED_WORDS


async def typed_slash(arg: str, system) -> str:
    """Owner commands over the canonical typed memory (view, edit, forget, export, consolidate)."""
    from brain.memory.jarvis_memory_system import MEMORY_KINDS

    parts = (arg or "").strip().split(None, 3)
    head = parts[0].lower() if parts else ""
    if head == "consolidate":
        r = await system.consolidate_memories()
        return f"Consolidated: merged {r['merged']}, removed {r['expired_removed']} expired, {r['remaining']} kept."
    sub = parts[1].lower() if len(parts) > 1 else "list"
    if sub in MEMORY_KINDS or sub == "list":
        items = await system.list_memories(kind=sub if sub in MEMORY_KINDS else None, limit=30)
        if not items:
            return "No typed memories yet. Try /memory typed add fact <text>."
        return "\n".join(f"{i['id']} [{i['kind']}] {i['content'][:100]}" for i in items) + "\n\n" + TYPED_HELP.splitlines()[0]
    if sub == "export":
        data = await system.export_memories()
        return f"Exported {data['count']} typed memories (use GET /memory/typed/export for the full JSON)."
    if sub == "add" and len(parts) >= 4:
        kind = parts[2].lower()
        if kind not in MEMORY_KINDS:
            return f"Unknown kind '{kind}'. Kinds: {', '.join(MEMORY_KINDS)}."
        r = await system.remember_typed(kind, parts[3], source="telegram_owner")
        return f"Saved as {r['id']}." if r.get("success") else f"I couldn't save that ({r.get('reason')})."
    if sub == "view" and len(parts) >= 3:
        rec = await system.view_memory(parts[2])
        return (f"[{rec['kind']}] {rec['content']}\nsource={rec['source']} freshness={rec['freshness']} "
                f"confidence={rec['confidence']}") if rec else "No typed memory with that id."
    if sub == "edit" and len(parts) >= 4:
        r = await system.edit_memory(parts[2], parts[3])
        return f"Updated ({r['id']})." if r.get("success") else "No typed memory with that id."
    if sub == "forget" and len(parts) >= 3:
        r = await system.forget_by_id(parts[2])
        return "Forgotten." if r.get("success") else "No typed memory with that id."
    return TYPED_HELP
