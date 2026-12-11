from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import get_current_user
from app.dependencies.feature_guard import buys_at_subscriber_price, effective_plan
from app.dependencies.tenant import can_manage_team
from app.services.stripe_billing import has_active_subscription
from app.services.credit_service import spendable_credits

from app.models.credit import CreditWallet, CreditTransaction
from app.models.user import User
from app.models.team import Team
from app.config import settings
from app.core.plan_features import (
    CREDIT_PACKS,
    PLAN_FEATURES,
    credit_pack_prices,
    PAYG_PLAN,
    PLANS,
    SALES_EMAIL,
    TRIAL_PLAN,
)


def _resolve_user_team(db: Session, user: User) -> Team:
    """Audit P1 #5: owner-or-member team lookup. Without this,
    invited team members couldn't see the wallet/transactions and
    the sidebar wallet card was empty.
    """
    from app.dependencies.tenant import active_team

    team = active_team(db, user)
    if team:
        return team
    raise HTTPException(status_code=404, detail="Team not found")

router = APIRouter(
    prefix="/billing",
    tags=["Billing"]
)






@router.get("/plans")
def list_plans():
    """Public: prices, pages and seats for the landing and billing pages. `available` is False until Stripe has a price."""
    return {
        "currency": "EUR",
        "contact_email": SALES_EMAIL,
        "trial": {**TRIAL_PLAN, "features": PLAN_FEATURES["TRIAL"]},
        "plans": [
            {
                **p,
                "price_per_page_eur": round(p["price_eur"] / p["credits"], 2),
                "features": PLAN_FEATURES[p["code"]],
                "available": bool(getattr(settings, f"STRIPE_PRICE_{p['code']}", None)),
            }
            for p in PLANS
        ],
        "payg": {**PAYG_PLAN, "features": PLAN_FEATURES["PAYG"]},
        "credit_packs": [
            {
                **pack,
                **credit_pack_prices(pack),
                "available": bool(getattr(settings, f"STRIPE_PRICE_CREDITS_{pack['credits']}", None)),
                "payg_available": bool(getattr(settings, f"STRIPE_PRICE_PAYG_CREDITS_{pack['credits']}", None)),
            }
            for pack in CREDIT_PACKS
        ],
    }


@router.get("/wallet")
def get_wallet(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):


    team = _resolve_user_team(db, current_user)


    wallet = (
        db.query(CreditWallet)
        .filter(CreditWallet.team_id == team.id)
        .first()
    )

    if not wallet:
        raise HTTPException(status_code=404, detail="Wallet not found")

    tier = effective_plan(db, current_user)
    features = PLAN_FEATURES.get(tier, {})

    trial_days_left = None
    if (
        (wallet.plan_type or "").upper() == "TRIAL"
        and wallet.subscription_expires_at
    ):
        delta = wallet.subscription_expires_at - datetime.utcnow()
        trial_days_left = max(0, int(delta.total_seconds() // 86400) + (1 if delta.total_seconds() > 0 else 0))

    return {
        "subscription_credits": wallet.subscription_credits,
        "purchased_credits": wallet.purchased_credits,
        "total_credits": wallet.subscription_credits + wallet.purchased_credits,
        # What an upload can use now; an ended plan's leftovers don't count.
        "spendable_credits": spendable_credits(wallet),
        "plan_type": wallet.plan_type,
        "subscription_status": wallet.subscription_status,
        "subscription_expires_at": wallet.subscription_expires_at,

        "tier": tier,


        "features": features,

        "trial_days_left": trial_days_left,
        # True: plan changes go through the Stripe portal, not a new checkout.
        "has_subscription": has_active_subscription(db, team),
        # Which pack price a checkout started now would charge.
        "pack_pricing": "subscriber" if buys_at_subscriber_price(db, current_user) else "payg",
        # The Stripe portal and plan changes are for the owner and team admins.
        "can_manage_billing": can_manage_team(db, team, current_user),
    }






@router.get("/transactions")
def get_transactions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):


    team = _resolve_user_team(db, current_user)

    transactions = (
        db.query(CreditTransaction)
        .join(CreditWallet)
        .filter(CreditWallet.team_id == team.id)
        .order_by(CreditTransaction.created_at.desc())
        .limit(100)
        .all()
    )

    return [
        {
            "id": t.id,
            "type": t.type,
            "amount": t.amount,
            "reference_id": t.reference_id,
            "created_at": t.created_at
        }
        for t in transactions
    ]