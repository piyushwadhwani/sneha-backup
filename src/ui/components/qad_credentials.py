"""QAD credentials form — used by the Download Raw Data page.

The form NEVER persists credentials to disk and reads QAD_PASSWORD from
the environment as a fallback. The TOTP code is always required.

Returns:
    dict with keys 'password' and 'totp' on submit, or None if the form
    was cancelled / not yet submitted.

The function must be called inside a streamlit page context.
"""
from __future__ import annotations

import os

import streamlit as st


_PASSWORD_ENV = "QAD_PASSWORD"
_TOTP_ENV = "QAD_AUTHENTICATOR_TOKEN"


def render_qad_credentials_form(
    *,
    form_key: str = "qad_credentials_form",
    title: str = "QAD credentials",
    submit_label: str = "Start Download",
) -> dict | None:
    """Render the QAD credentials form.

    Args:
        form_key:     Stable key for the Streamlit form (must be unique on
                      the page if rendered more than once).
        title:        Heading inside the form.
        submit_label: Label for the primary submit button.

    Returns:
        ``{'password': str, 'totp': str}`` if the user clicked the submit
        button with a non-empty TOTP, otherwise ``None``.  When the user
        leaves the password blank and ``QAD_PASSWORD`` is set, an empty
        string is returned so the downloader falls back to the env var.
    """
    env_pwd = os.environ.get(_PASSWORD_ENV, "").strip()
    env_present = bool(env_pwd)
    env_totp = os.environ.get(_TOTP_ENV, "").strip()

    st.markdown(f"**{title}**")
    if env_present:
        st.info(
            f"Using password from environment variable `{_PASSWORD_ENV}`. "
            "Leave the field blank to use it, or type a new password to "
            "override for this run.",
            icon="🔐",
        )
    else:
        st.warning(
            f"`{_PASSWORD_ENV}` is not set. Enter your QAD password below.",
            icon="⚠️",
        )

    with st.form(form_key, clear_on_submit=False):
        password = st.text_input(
            "Password",
            type="password",
            value=env_pwd,
            help=(
                f"Pre-filled from {_PASSWORD_ENV}."
                if env_present
                else "Required — not persisted."
            ),
            key=f"{form_key}__password",
        )
        totp = st.text_input(
            "TOTP code",
            value=env_totp,
            max_chars=12,
            help=(
                f"Pre-filled from {_TOTP_ENV}."
                if env_totp
                else "One-time code from your authenticator app."
            ),
            key=f"{form_key}__totp",
        )

        col_submit, col_cancel = st.columns(2)
        with col_submit:
            submitted = st.form_submit_button(
                submit_label,
                type="primary",
                use_container_width=True,
            )
        with col_cancel:
            cancelled = st.form_submit_button(
                "Cancel",
                use_container_width=True,
            )

    if cancelled:
        st.session_state.pop(f"{form_key}__totp", None)
        st.session_state.pop(f"{form_key}__password", None)
        # st.rerun() from inside an @st.dialog body is the documented way to
        # dismiss the modal. Just returning None leaves it open.
        st.rerun()

    if not submitted:
        return None

    totp_clean = (totp or "").strip()
    if not totp_clean:
        st.error("TOTP code is required.")
        return None

    pwd_clean = (password or "").strip()
    if not env_present and not pwd_clean:
        st.error(
            f"Password is required because `{_PASSWORD_ENV}` is not set."
        )
        return None

    return {"password": pwd_clean, "totp": totp_clean}
