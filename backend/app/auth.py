from typing import Any, Optional

from fastapi import Header, HTTPException

from app.services.supabase_client import get_supabase_anon


def _extract_user_id(get_user_response: Any) -> Optional[str]:
    user = getattr(get_user_response, "user", None)
    if user is None:
        data = getattr(get_user_response, "data", None)
        if data is not None:
            user = getattr(data, "user", None)
            if user is None and isinstance(data, dict):
                user = data.get("user")

    if user is None:
        return None
    if isinstance(user, dict):
        return user.get("id")
    return getattr(user, "id", None)


def get_current_user_id(authorization: str = Header(default="")) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        response = get_supabase_anon().auth.get_user(token)
        user_id = _extract_user_id(response)
    except Exception:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if not user_id:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user_id

