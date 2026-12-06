import logging
import os
from pathlib import Path
from typing import Any, Dict, Tuple

import streamlit as st
from supabase import Client, create_client

logger = logging.getLogger("ats_resume_scorer")


def _candidate_env_paths() -> list[Path]:
    """Walk upward from this file to locate `.env` in the project root, `backend/`, or cwd."""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    for parent in [here.parent, *here.parents]:
        candidates.append(parent / ".env")
        candidates.append(parent / "backend" / ".env")
        if (parent / "backend").is_dir():
            break
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path.cwd() / "backend" / ".env")

    seen: set[Path] = set()
    unique: list[Path] = []
    for p in candidates:
        resolved = p.resolve(strict=False)
        if resolved not in seen:
            seen.add(resolved)
            unique.append(p)
    return unique


def _load_env_files() -> None:
    """Load .env via python-dotenv if available, plus a direct fallback parser."""
    env_paths = [p for p in _candidate_env_paths() if p.is_file()]

    try:
        from dotenv import load_dotenv

        for path in env_paths:
            load_dotenv(dotenv_path=path, override=False)
    except ImportError:
        pass

    for path in env_paths:
        try:
            for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and v and not os.getenv(k):
                    os.environ[k] = v
        except Exception as exc:
            logger.warning(f"Could not read {path}: {exc}")


_load_env_files()


def _secret(key: str, section: str = "supabase") -> str:
    """Read from os.environ (reloading .env if empty), then st.secrets."""
    val = os.getenv(key, "").strip().strip('"').strip("'")
    if val:
        return val

    _load_env_files()
    val = os.getenv(key, "").strip().strip('"').strip("'")
    if val:
        return val

    try:
        sec = st.secrets[section]
        if key in sec and sec[key]:
            return str(sec[key]).strip()
    except Exception:
        pass

    try:
        if key in st.secrets and st.secrets[key]:
            return str(st.secrets[key]).strip()
    except Exception:
        pass

    return ""


def _get_config() -> Tuple[str, str, str]:
    url = _secret("SUPABASE_URL")
    anon_key = _secret("SUPABASE_ANON_KEY")
    redirect_url = (
        _secret("AUTH_REDIRECT_URL")
        or _secret("redirect_uri", "google_oauth")
        or "http://localhost:8501"
    )
    return url, anon_key, redirect_url


def _missing_config() -> str | None:
    url, anon_key, _ = _get_config()
    if not url or not anon_key:
        checked = ", ".join(str(p) for p in _candidate_env_paths())
        return (
            "Supabase is not configured — set SUPABASE_URL and SUPABASE_ANON_KEY "
            f"in .env (checked: {checked})"
        )
    if not url.startswith("https://") or ".supabase.co" not in url:
        return f"Invalid SUPABASE_URL ({url!r}) — expected https://<project-ref>.supabase.co"
    return None


@st.cache_resource
def _create_cached_client(url: str, anon_key: str) -> Client:
    """Cached singleton keyed by credentials — preserves PKCE state across reruns."""
    return create_client(url, anon_key)


def get_client() -> Client | None:
    if _missing_config():
        return None
    url, anon_key, _ = _get_config()
    return _create_cached_client(url, anon_key)


def _session_dict(session, user) -> Dict[str, Any]:
    return {
        "access_token": session.access_token,
        "refresh_token": session.refresh_token,
        "user_id": user.id,
        "email": user.email,
    }


def sign_in_with_password(email: str, password: str) -> Dict[str, Any]:
    err = _missing_config()
    if err:
        return {"error": err}
    try:
        client = get_client()
        if client is None:
            return {"error": _missing_config()}
        resp = client.auth.sign_in_with_password(
            {"email": email, "password": password}
        )
        if not resp.session or not resp.user:
            return {"error": "Invalid credentials"}
        return _session_dict(resp.session, resp.user)
    except Exception as exc:
        logger.warning(f"sign_in_with_password failed: {exc}")
        return {"error": _humanize(exc)}


def sign_up_with_password(email: str, password: str) -> Dict[str, Any]:
    err = _missing_config()
    if err:
        return {"error": err}
    try:
        client = get_client()
        if client is None:
            return {"error": _missing_config()}
        resp = client.auth.sign_up({"email": email, "password": password})
        if resp.session and resp.user:
            return _session_dict(resp.session, resp.user)
        if resp.user:
            return {"pending_confirmation": True, "email": email}
        return {"error": "Sign-up failed"}
    except Exception as exc:
        logger.warning(f"sign_up failed: {exc}")
        return {"error": _humanize(exc)}


def google_oauth_url() -> Dict[str, Any]:
    err = _missing_config()
    if err:
        return {"error": err}
    try:
        client = get_client()
        if client is None:
            return {"error": _missing_config()}
        _, _, redirect_url = _get_config()
        resp = client.auth.sign_in_with_oauth({
            "provider": "google",
            "options": {"redirect_to": redirect_url},
        })
        return {"url": resp.url}
    except Exception as exc:
        logger.warning(f"oauth url generation failed: {exc}")
        return {"error": _humanize(exc)}


def exchange_code_for_session(auth_code: str) -> Dict[str, Any]:
    """Called once after the OAuth provider redirects back with `?code=...`."""
    err = _missing_config()
    if err:
        return {"error": err}
    client = get_client()
    if client is None:
        return {"error": _missing_config()}
    try:
        _, _, redirect_url = _get_config()
        storage_key = f"{client.auth._storage_key}-code-verifier"
        code_verifier = client.auth._storage.get_item(storage_key) or ""
        resp = client.auth.exchange_code_for_session({
            "auth_code": auth_code,
            "code_verifier": code_verifier,
            "redirect_to": redirect_url,
        })
        if not resp.session or not resp.user:
            return {"error": "OAuth exchange returned no session"}
        return _session_dict(resp.session, resp.user)
    except Exception as exc:
        logger.warning(f"exchange_code_for_session failed: {exc}")
        return {"error": _humanize(exc)}


def sign_out() -> None:
    if _missing_config():
        return
    try:
        client = get_client()
        if client is not None:
            client.auth.sign_out()
    except Exception as exc:
        logger.warning(f"sign_out failed: {exc}")


def _humanize(exc: Exception) -> str:
    msg = str(exc)
    if "invalid_grant" in msg.lower() or "invalid login" in msg.lower():
        return "Wrong email or password"
    if "user already registered" in msg.lower() or "already been registered" in msg.lower():
        return "An account with this email already exists — try signing in"
    if "password should be at least" in msg.lower():
        return "Password too short (Supabase default is 6 characters)"
    return msg