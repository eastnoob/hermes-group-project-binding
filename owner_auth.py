"""Fail-closed checks for management actions that require the room owner."""

from __future__ import annotations


def require_current_room_owner(state: dict, session_id: str) -> str:
    """Return the verified room owner subject for an authenticated session."""
    if not isinstance(state, dict) or not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("owner identity is unavailable")
    room = state.get("room")
    sessions = state.get("authenticated_sessions")
    owner_subject = room.get("owner_subject") if isinstance(room, dict) else None
    current_subject = sessions.get(session_id) if isinstance(sessions, dict) else None
    if not isinstance(owner_subject, str) or not owner_subject.strip():
        raise ValueError("owner identity is unavailable")
    if not isinstance(current_subject, str) or not current_subject.strip():
        raise ValueError("owner identity is unavailable")
    if current_subject != owner_subject:
        raise ValueError("current session is not the room owner")
    return owner_subject
