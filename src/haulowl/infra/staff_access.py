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
        sess_hash = token_hash(token)
        if getattr(self.accounts, "mongo_only", False) and self.accounts.mongo is not None:
            await asyncio.to_thread(self.accounts.mongo.create_staff_session, sess_hash, role, expires_at)
            return token, expires_at
        await asyncio.to_thread(self.accounts.execute, "DELETE FROM staff_sessions WHERE expires_at <= ?", (now,))
        await asyncio.to_thread(
            self.accounts.execute,
            "INSERT INTO staff_sessions (session_hash, role, expires_at) VALUES (?, ?, ?)",
            (sess_hash, role, expires_at),
        )
        if getattr(self.accounts, "hybrid", None) is not None:
            self.accounts.hybrid.outbox.enqueue(
                entity_type="staff_session",
                entity_id=sess_hash,
                operation="create",
                payload={"session_hash": sess_hash, "role": role, "expires_at_ts": expires_at},
            )
            await asyncio.to_thread(self.accounts.hybrid.coordinator.try_sync_fast_path)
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
        if getattr(self.accounts, "mongo_only", False) and self.accounts.mongo is not None:
            inserted = await asyncio.to_thread(
                self.accounts.mongo.register_staff, role, normalized, name.strip(), salt, hashed
            )
        else:
            inserted = await asyncio.to_thread(
                self.accounts.execute,
                """INSERT INTO staff_accounts (role, username, name, salt, password_hash)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT (role, username) DO NOTHING""",
                (role, normalized, name.strip(), salt, hashed),
            )
            if inserted and getattr(self.accounts, "hybrid", None) is not None:
                self.accounts.hybrid.outbox.enqueue(
                    entity_type="staff_account",
                    entity_id=f"{role}:{normalized}",
                    operation="register",
                    payload={
                        "role": role,
                        "username": normalized,
                        "name": name.strip(),
                        "salt": salt,
                        "password_hash": hashed,
                    },
                )
                await asyncio.to_thread(self.accounts.hybrid.coordinator.try_sync_fast_path)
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

        row = None
        if getattr(self.accounts, "mongo_only", False) and self.accounts.mongo is not None:
            row = await asyncio.to_thread(self.accounts.mongo.find_staff, role, normalized)
        else:
            rows = await asyncio.to_thread(
                self.accounts.execute,
                "SELECT salt, password_hash FROM staff_accounts WHERE role = ? AND username = ?",
                (role, normalized),
                rows=True,
            )
            if rows:
                row = rows[0]
            elif getattr(self.accounts, "hybrid", None) is not None and self.accounts.mongo is not None:
                try:
                    row = await asyncio.to_thread(self.accounts.mongo.find_staff, role, normalized)
                except Exception:
                    row = None
        if not row:
            return None
        async with self.password_checks:
            db_candidate = await asyncio.to_thread(password_hash, password, row["salt"])
        if not secrets.compare_digest(db_candidate, row["password_hash"]):
            return None
        return await self._create_session(role)

    async def role_for(self, authorization):
        if not authorization or not authorization.startswith(f"Bearer {self.session_prefix}"):
            return None
        sess_hash = token_hash(authorization[7:])
        now_ts = int(time())
        if getattr(self.accounts, "mongo_only", False) and self.accounts.mongo is not None:
            role = await asyncio.to_thread(self.accounts.mongo.staff_role_for, sess_hash, now_ts)
            return role if role in self.roles else None
        rows = await asyncio.to_thread(
            self.accounts.execute,
            "SELECT role FROM staff_sessions WHERE session_hash = ? AND expires_at > ?",
            (sess_hash, now_ts),
            rows=True,
        )
        if rows and rows[0]["role"] in self.roles:
            return rows[0]["role"]
        if getattr(self.accounts, "hybrid", None) is not None and self.accounts.mongo is not None:
            try:
                role = await asyncio.to_thread(self.accounts.mongo.staff_role_for, sess_hash, now_ts)
                return role if role in self.roles else None
            except Exception:
                return None
        return None

    async def logout(self, authorization):
        if authorization and authorization.startswith(f"Bearer {self.session_prefix}"):
            sess_hash = token_hash(authorization[7:])
            if getattr(self.accounts, "mongo_only", False) and self.accounts.mongo is not None:
                await asyncio.to_thread(self.accounts.mongo.delete_staff_session, sess_hash)
                return
            await asyncio.to_thread(
                self.accounts.execute, "DELETE FROM staff_sessions WHERE session_hash = ?",
                (sess_hash,),
            )
            if getattr(self.accounts, "hybrid", None) is not None:
                self.accounts.hybrid.outbox.enqueue(
                    entity_type="staff_session",
                    entity_id=sess_hash,
                    operation="delete",
                    payload={"session_hash": sess_hash},
                )
                await asyncio.to_thread(self.accounts.hybrid.coordinator.try_sync_fast_path)
