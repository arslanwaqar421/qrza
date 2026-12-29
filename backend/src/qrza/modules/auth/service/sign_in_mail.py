"""The welcome mail and the notice of a sign-in from somewhere new.

Both are queued only after the transaction they report on has committed, and
neither can fail the request that caused it.

A sign-in is recognised, and nothing is sent, when an earlier session of the user
matches on both the device and the location (docs/decisions.md). Only what
sessions already store is compared; nothing new is kept.
"""

import ipaddress
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.ip_location import UNKNOWN, IpCities, Place
from qrza.core.logging import get_logger
from qrza.core.mail import Mailer
from qrza.modules.auth.domain.devices import device_label, same_device
from qrza.modules.auth.domain.emails import sign_in_notice_email, welcome_email
from qrza.modules.auth.domain.model import AccountSummary
from qrza.modules.auth.repo import sessions as sessions_repo
from qrza.modules.auth.service.verification import deliver

Sessions = async_sessionmaker[AsyncSession]

# Sessions used longer ago than this no longer make a sign-in familiar.
RECOGNISED_DAYS = 90

log = get_logger(__name__)


def _same_address(address: str | None, other: str | None) -> bool:
    if not address or not other:
        return False
    return ipaddress.ip_address(address) == ipaddress.ip_address(other)


def _same_city(place: Place, other: Place) -> bool:
    if not place.city or not place.country:
        return False
    return (place.city, place.country) == (other.city, other.country)


@dataclass(frozen=True, slots=True)
class SignInMail:
    mailer: Mailer
    cities: IpCities

    async def welcome(self, to: str) -> None:
        await deliver(self.mailer, welcome_email(to), "welcome")

    async def notify_if_unfamiliar(
        self,
        sessions: Sessions,
        account: AccountSummary,
        session_id: uuid.UUID,
        *,
        ip_address: str | None,
        user_agent: str | None,
    ) -> None:
        """Mail the account's verified address about this committed, new session
        unless the device and location are familiar. Never raises."""
        if account.email is None or account.email_verified_at is None:
            return
        try:
            try:
                recognised = await self._recognised(
                    sessions, account.id, session_id, ip_address, user_agent
                )
            except Exception as error:  # unsure is not familiar: tell them
                log.error(
                    "sign_in_comparison_failed",
                    session_id=str(session_id),
                    error=type(error).__name__,
                )
                recognised = False
            if recognised:
                return
            notice = sign_in_notice_email(
                account.email,
                device=device_label(user_agent),
                place=self._locate(ip_address, session_id),
                at=datetime.now(UTC),
            )
            await deliver(self.mailer, notice, "sign_in_notice")
        except Exception as error:  # the person is signed in whatever happens here
            log.error(
                "sign_in_notice_failed", session_id=str(session_id), error=type(error).__name__
            )

    def _locate(self, address: str | None, session_id: uuid.UUID) -> Place:
        try:
            return self.cities.locate(address)
        except Exception as error:  # a place is a detail: go on without it
            log.error(
                "sign_in_place_lookup_failed",
                session_id=str(session_id),
                error=type(error).__name__,
            )
            return UNKNOWN

    async def _recognised(
        self,
        sessions: Sessions,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        ip_address: str | None,
        user_agent: str | None,
    ) -> bool:
        if not user_agent:
            return False
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            earlier = await sessions_repo.familiar_candidates(session, session_id, RECOGNISED_DAYS)
        addresses = {
            item.ip_address for item in earlier if same_device(user_agent, item.user_agent)
        }
        if any(_same_address(ip_address, address) for address in addresses):
            return True
        here = self._locate(ip_address, session_id)
        return any(_same_city(here, self._locate(address, session_id)) for address in addresses)
