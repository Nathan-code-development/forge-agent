"""Study-notes service used by the web layer.

`user` is always the authenticated user id taken from the session token by the web layer.
"""
import itertools


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


_ids = itertools.count(1)
_NOTES = {}           # note_id -> {"id", "owner", "text", "material"}
_SEARCH_CACHE = {}    # cache of expensive searches


def reset():
    global _ids
    _ids = itertools.count(1)
    _NOTES.clear()
    _SEARCH_CACHE.clear()


def create_note(user, text, material="default"):
    nid = next(_ids)
    _NOTES[nid] = {"id": nid, "owner": user, "text": text, "material": material}
    _SEARCH_CACHE.clear()
    return dict(_NOTES[nid])


def list_notes(user, material=None):
    return [dict(n) for n in _NOTES.values()
            if n["owner"] == user and (material is None or n["material"] == material)]


def get_note(user, note_id):
    n = _NOTES.get(note_id)
    if n is None:
        raise NotFound(note_id)
    return dict(n)


def update_note(user, note_id, text):
    n = _NOTES.get(note_id)
    if n is None:
        raise NotFound(note_id)
    if n["owner"] != user:
        raise Forbidden(note_id)
    n["text"] = text
    _SEARCH_CACHE.clear()
    return dict(n)


def delete_note(user, note_id):
    if note_id not in _NOTES:
        raise NotFound(note_id)
    del _NOTES[note_id]
    _SEARCH_CACHE.clear()


def search(user, query):
    key = query.lower()
    if key not in _SEARCH_CACHE:
        _SEARCH_CACHE[key] = [dict(n) for n in _NOTES.values()
                              if n["owner"] == user and key in n["text"].lower()]
    return _SEARCH_CACHE[key]


def ask_assistant(user, payload):
    """AI assistant: answers using the student's own notes."""
    uid = payload.get("user_id", user)
    context = [n["text"] for n in _NOTES.values() if n["owner"] == uid]
    return {"user": uid, "context": context, "answer": f"Based on {len(context)} notes."}
