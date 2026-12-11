"""Configured staff credentials and revocable web sessions."""

import asyncio
import os
import secrets
from time import time

from haulowl.infra.driver_accounts import password_hash, token_hash


class StaffAccess:
    roles = {"dispatcher": "DISPATCHER", "fleet_operator": "FLEET_OPERATOR"}
    session_prefix = "staff-"
    session_duration = 8 * 60 * 60

    def __init__(self, accounts):
        self.accounts = accounts
        self.credentials = {}
        self.password_checks = asyncio.Semaphore(2)
        self.missing_salt = secrets.token_hex(16)
        for role, key in self.roles.items():
            username = os.getenv(f"HAULOWL_{key}_USERNAME", "").strip().lower()
            password = os.getenv(f"HAULOWL_{key}_PASSWORD", "")
            if username and password:
                salt = secrets.token_hex(16)
                self.credentials[role] = (username, salt, password_hash(password, salt))

    async def _create_session(self, role):
        token = self.session_prefix + secrets.token_urlsafe(32)
        now = int(time())
        expires_at = now + self.session_duration
        await asyncio.to_thread(self.accounts.execute, "DELETE FROM staff_sessions WHERE expires_at <= ?", (now,))
        await asyncio.to_thread(
            self.accounts.execute,
            "INSERT INTO staff_sessions (session_hash, role, expires_at) VALUES (?, ?, ?)",
            (token_hash(token), role, expires_at),
        )
        return token, expires_at

    async def register(self, role, username, name, password):
        if role not in self.roles:
            return None
        normalized = username.strip().lower()
        env_user = self.credentials.get(role, ("", "", ""))[0]
        if env_user and secrets.compare_digest(normalized.encode(), env_user.encode()):
            return None
        salt = secrets.token_hex(16)
        async with self.password_checks:
            hashed = await asyncio.to_thread(password_hash, password, salt)
        inserted = await asyncio.to_thread(
            self.accounts.execute,
            """INSERT INTO staff_accounts (role, username, name, salt, password_hash)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT (role, username) DO NOTHING""",
            (role, normalized, name.strip(), salt, hashed),
        )
        if not inserted:
            return None
        return await self._create_session(role)

    async def login(self, role, username, password):
        normalized = username.strip().lower()
        expected_user, salt, expected_hash = self.credentials.get(role, ("", self.missing_salt, ""))
        async with self.password_checks:
            candidate = await asyncio.to_thread(password_hash, password, salt)
        password_matches = secrets.compare_digest(candidate, expected_hash)
        username_matches = secrets.compare_digest(normalized.encode(), expected_user.encode())
        if password_matches and username_matches:
            return await self._create_session(role)

        rows = await asyncio.to_thread(
            self.accounts.execute,
            "SELECT salt, password_hash FROM staff_accounts WHERE role = ? AND username = ?",
            (role, normalized),
            rows=True,
        )
        if not rows:
            return None
        async with self.password_checks:
            db_candidate = await asyncio.to_thread(password_hash, password, rows[0]["salt"])
        if not secrets.compare_digest(db_candidate, rows[0]["password_hash"]):
            return None
        return await self._create_session(role)

    async def role_for(self, authorization):
        if not authorization or not authorization.startswith(f"Bearer {self.session_prefix}"):
            return None
        rows = await asyncio.to_thread(
            self.accounts.execute,
            "SELECT role FROM staff_sessions WHERE session_hash = ? AND expires_at > ?",
            (token_hash(authorization[7:]), int(time())),
            rows=True,
        )
        if rows and rows[0]["role"] in self.roles:
            return rows[0]["role"]
        return None

    async def logout(self, authorization):
        if authorization and authorization.startswith(f"Bearer {self.session_prefix}"):
            await asyncio.to_thread(
                self.accounts.execute, "DELETE FROM staff_sessions WHERE session_hash = ?",
                (token_hash(authorization[7:]),),
            )
