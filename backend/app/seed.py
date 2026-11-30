from decimal import Decimal
import os

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import Account, Currency, ReferenceValue, ReferenceVersion

CURRENCIES = [
    ("AIR", "Air Points", "2"),
    ("SHOP", "Shop Points", "1"),
    ("STAY", "Stay Points", "3"),
]


def main():
    engine = create_engine(
        os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:password@localhost:5432/rewardtrade",
        )
    )
    with Session(engine) as session, session.begin():
        for code, name, _ in CURRENCIES:
            if session.get(Currency, code) is None:
                session.add(Currency(code=code, name=name))
                session.flush()
            for owner in ("platform:faucet", "platform:exchange"):
                if (
                    session.scalar(
                        select(Account).where(
                            Account.owner_key == owner, Account.currency_code == code
                        )
                    )
                    is None
                ):
                    session.add(
                        Account(
                            owner_type="PLATFORM",
                            owner_key=owner,
                            currency_code=code,
                            available=Decimal(0),
                            reserved=Decimal(0),
                        )
                    )
        if (
            session.scalar(
                select(ReferenceVersion.id)
                .where(ReferenceVersion.sealed.is_(True))
                .limit(1)
            )
            is None
        ):
            version = ReferenceVersion(sealed=False)
            session.add(version)
            session.flush()
            for code, _, value in CURRENCIES:
                session.add(
                    ReferenceValue(
                        version_id=version.id, currency_code=code, value=Decimal(value)
                    )
                )
            session.flush()
            version.sealed = True


if __name__ == "__main__":
    main()
