from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from datetime import datetime

from app.models.credit import CreditWallet, CreditTransaction






TRIAL_TOPUP_REFERENCE = "trial_topup:{target}"

_TOP_UP_TRIALS = text("""
    WITH due AS (
        SELECT w.id, :target - COALESCE(w.subscription_credits, 0) AS amount
          FROM credit_wallets w
         WHERE upper(w.plan_type) = 'TRIAL'
           AND (w.subscription_expires_at IS NULL OR w.subscription_expires_at > timezone('utc', now()))
           AND COALESCE(w.subscription_credits, 0) < :target
           AND NOT EXISTS (
               SELECT 1 FROM credit_transactions t WHERE t.wallet_id = w.id AND t.reference_id = :ref)
         FOR UPDATE OF w
    ), bumped AS (
        UPDATE credit_wallets w SET subscription_credits = :target FROM due WHERE w.id = due.id
    )
    INSERT INTO credit_transactions (id, wallet_id, type, amount, reference_id, created_at)
    SELECT gen_random_uuid(), due.id, 'TRIAL_GRANT', due.amount, :ref, timezone('utc', now()) FROM due
    RETURNING wallet_id
""")


def top_up_trial_wallets(bind, target: int) -> int:
    """Raise running trials below `target` credits to it, once per wallet, with a ledger row. Returns wallets topped up."""
    ref = TRIAL_TOPUP_REFERENCE.format(target=target)
    return len(bind.execute(_TOP_UP_TRIALS, {"target": target, "ref": ref}).fetchall())


class WalletNotFoundError(Exception):
    pass


class InsufficientCreditsError(Exception):
    def __init__(self, needed: int = 0, available: int = 0):
        super().__init__("Insufficient credits")
        self.needed = needed
        self.available = available


def spendable_credits(wallet: CreditWallet, now: datetime | None = None) -> int:
    """Credits the wallet can spend now: an inactive or expired plan's leftovers don't count."""
    now = now or datetime.utcnow()
    live = wallet.subscription_status in ("ACTIVE", "TRIAL") and not (
        wallet.subscription_expires_at and wallet.subscription_expires_at < now
    )
    return (wallet.subscription_credits if live else 0) + wallet.purchased_credits


class DuplicateTransactionError(Exception):
    pass






class CreditService:

    @staticmethod
    def deduct_credits(
        db: Session,
        team_id: str,
        amount: int,
        reference_id: str | None = None,
    ) -> int:
        """
         FIXED:

        - Single source of truth
        - Subscription expiry handled here
        - Idempotency via reference_id
        - Row-level locking
        - No commit inside service

        Returns remaining total credits.
        """

        wallet = (
            db.query(CreditWallet)
            .filter(CreditWallet.team_id == team_id)
            .with_for_update()
            .first()
        )

        if not wallet:
            raise WalletNotFoundError("Credit wallet not found")




        now = datetime.utcnow()

        if (
            wallet.subscription_status in ("ACTIVE", "TRIAL")
            and wallet.subscription_expires_at
            and wallet.subscription_expires_at < now
        ):
            wallet.subscription_status = "EXPIRED"
            wallet.subscription_credits = 0




        if reference_id:
            existing = (
                db.query(CreditTransaction)
                .filter(CreditTransaction.reference_id == reference_id)
                .first()
            )

            if existing:
                raise DuplicateTransactionError("Duplicate credit transaction")




        # An inactive subscription's leftover credits can't be spent.
        spendable_subscription = (
            wallet.subscription_credits if wallet.subscription_status in ("ACTIVE", "TRIAL") else 0
        )
        total_available = spendable_subscription + wallet.purchased_credits

        if total_available < amount:
            raise InsufficientCreditsError(needed=amount, available=total_available)

        from_subscription = min(spendable_subscription, amount)
        from_purchased = amount - from_subscription
        wallet.subscription_credits -= from_subscription
        wallet.purchased_credits -= from_purchased




        if wallet.subscription_credits < 0 or wallet.purchased_credits < 0:
            raise Exception("Credit integrity violation")




        transaction = CreditTransaction(
            wallet_id=wallet.id,
            type="USAGE",
            amount=-amount,
            reference_id=reference_id,
            from_subscription=from_subscription,
            from_purchased=from_purchased,
        )

        db.add(transaction)

        return wallet.subscription_credits + wallet.purchased_credits





    @staticmethod
    def grant_subscription_credits(
        db: Session,
        team_id: str,
        amount: int,
    ) -> None:

        wallet = (
            db.query(CreditWallet)
            .filter(CreditWallet.team_id == team_id)
            .with_for_update()
            .first()
        )

        if not wallet:
            raise WalletNotFoundError("Credit wallet not found")

        wallet.subscription_credits = amount

        transaction = CreditTransaction(
            wallet_id=wallet.id,
            type="SUBSCRIPTION_GRANT",
            amount=amount,
        )

        db.add(transaction)





    @staticmethod
    def grant_purchased_credits(
        db: Session,
        team_id: str,
        amount: int,
    ) -> None:

        wallet = (
            db.query(CreditWallet)
            .filter(CreditWallet.team_id == team_id)
            .with_for_update()
            .first()
        )

        if not wallet:
            raise WalletNotFoundError("Credit wallet not found")

        wallet.purchased_credits += amount

        transaction = CreditTransaction(
            wallet_id=wallet.id,
            type="PURCHASE",
            amount=amount,
        )

        db.add(transaction)

    @staticmethod
    def refund_usage(db: Session, reference_id: str, reason: str = "REFUND") -> int:
        """Reverse the USAGE transaction for reference_id once. Returns credits refunded."""
        usage = (
            db.query(CreditTransaction)
            .filter(
                CreditTransaction.reference_id == reference_id,
                CreditTransaction.type == "USAGE",
            )
            .first()
        )
        if not usage or not usage.amount:
            return 0
        # Lock first so two concurrent refunds serialise on the wallet row before the duplicate check.
        wallet = (
            db.query(CreditWallet)
            .filter(CreditWallet.id == usage.wallet_id)
            .with_for_update()
            .first()
        )
        if not wallet:
            return 0
        refund_ref = f"refund:{reference_id}"
        db.flush()
        if db.query(CreditTransaction).filter(CreditTransaction.reference_id == refund_ref).first():
            return 0
        amount = -usage.amount
        if usage.from_subscription is not None and usage.from_purchased is not None:
            # Each part goes back to the bucket it came from: purchased credits survive a renewal, subscription ones don't.
            wallet.subscription_credits += usage.from_subscription
            wallet.purchased_credits += usage.from_purchased
        elif wallet.subscription_status in ("ACTIVE", "TRIAL"):
            # Charges from before the split was recorded.
            wallet.subscription_credits += amount
        else:
            wallet.purchased_credits += amount
        db.add(CreditTransaction(
            wallet_id=wallet.id,
            type=reason,
            amount=amount,
            reference_id=refund_ref,
        ))
        db.flush()
        return amount
