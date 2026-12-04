import os
import uuid
import copy
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, HTTPException, Depends, Request, status, Header
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from api.auth import get_current_user_required
from api.schemas import UserSession
from api.db import SessionLocal
from api.models import UserBillingModel, StripeEventModel
from api.config import settings
from api.rate_limiter import check_rate_limit
from api.repositories.business_data import get_plan, get_plans
from api.timeutil import utc_now_iso

router = APIRouter(prefix="/api/billing", tags=["Billing"])

def _get_user_billing(user_id: str) -> Dict[str, Any]:
    with SessionLocal() as db:
        record = db.query(UserBillingModel).filter(UserBillingModel.user_id == user_id).first()
        if record:
            return {
                "tier": record.tier,
                "status": record.status,
                "renewal_date": record.renewal_date,
                "payment_method": record.payment_method or "None",
                "features": copy.deepcopy(record.features or []),
                "quotas": copy.deepcopy(record.quotas or {})
            }

        free_plan = get_plan(db, "free") or {"id": "free", "features": [], "quotas": {}}
        default_data = {
            "tier": free_plan["id"],
            "status": "active",
            "renewal_date": None,
            "payment_method": "None",
            "features": list(free_plan["features"]),
            "quotas": dict(free_plan["quotas"]),
        }
        try:
            db_record = UserBillingModel(
                user_id=user_id,
                tier=free_plan["id"],
                status="active",
                renewal_date=None,
                payment_method="None",
                features=default_data["features"],
                quotas=default_data["quotas"],
                payment_history=[]
            )
            db.add(db_record)
            db.commit()
        except Exception:
            db.rollback()
        return default_data

def _save_user_billing(user_id: str, billing_data: Dict[str, Any]) -> None:
    with SessionLocal() as db:
        record = db.query(UserBillingModel).filter(UserBillingModel.user_id == user_id).first()
        if record:
            record.tier = billing_data.get("tier", record.tier)
            record.status = billing_data.get("status", record.status)
            record.renewal_date = billing_data.get("renewal_date", record.renewal_date)
            record.payment_method = billing_data.get("payment_method", record.payment_method)
            record.features = billing_data.get("features", record.features)
            record.quotas = billing_data.get("quotas", record.quotas)
            db.commit()
        else:
            try:
                db_record = UserBillingModel(
                    user_id=user_id,
                    tier=billing_data.get("tier", "free"),
                    status=billing_data.get("status", "active"),
                    renewal_date=billing_data.get("renewal_date"),
                    payment_method=billing_data.get("payment_method"),
                    features=billing_data.get("features", []),
                    quotas=billing_data.get("quotas", {}),
                    payment_history=[]
                )
                db.add(db_record)
                db.commit()
            except Exception:
                db.rollback()

class CheckoutRequest(BaseModel):
    tier: str  # "pro" or "unlimited"
    billing_period: Optional[str] = "monthly"

class PromoCodeRequest(BaseModel):
    code: str

@router.get("/entitlements")
def get_entitlements(user: UserSession = Depends(get_current_user_required)):
    return _get_user_billing(user.id)

@router.post("/checkout")
def create_checkout_session(
    req: CheckoutRequest,
    user: UserSession = Depends(get_current_user_required)
):
    """
    Creates a real Stripe checkout session when STRIPE_SECRET_KEY is configured.
    Never simulates payments or returns synthetic checkout URLs in production.
    """
    stripe_key = settings.STRIPE_SECRET_KEY
    if not stripe_key:
        if settings.ENVIRONMENT == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Billing not configured. Set STRIPE_SECRET_KEY in production to process paid subscriptions."
            )
        # In non-production/development mode, simulate sandbox checkout session for test isolation
        user_billing = _get_user_billing(user.id)
        user_billing["tier"] = req.tier
        user_billing["status"] = "active"
        _save_user_billing(user.id, user_billing)
        return {
            "checkout_session_id": f"cs_test_mock_{user.id}",
            "url": f"{settings.FRONTEND_URL}/billing?session_id=cs_test_mock_{user.id}&success=true",
            "tier": req.tier,
            "message": "Development sandbox checkout initialized (no real charge processed)."
        }

    # Resolve plan & Stripe price ID from DB plan catalog (never duplicate price IDs in DB)
    with SessionLocal() as db:
        plan = get_plan(db, req.tier)
    if not plan:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown subscription tier '{req.tier}'.")
    price_id = plan.get("stripe_price_id")
    if not price_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Billing not configured for tier '{req.tier}'. Missing Stripe price ID."
        )

    try:
        import stripe
        stripe.api_key = stripe_key

        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": price_id, "quantity": 1}],
            mode="subscription",
            allow_promotion_codes=True,
            success_url=f"{settings.FRONTEND_URL}/billing?session_id={{CHECKOUT_SESSION_ID}}&success=true",
            cancel_url=f"{settings.FRONTEND_URL}/billing?canceled=true",
            client_reference_id=user.id,
            customer_email=user.email,
            metadata={"user_id": user.id, "tier": req.tier}
        )
        return {
            "checkout_session_id": session.id,
            "url": session.url,
            "tier": req.tier,
            "message": "Stripe checkout session initialized."
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Stripe checkout initialization failed: {str(e)}"
        )

@router.post("/cancel")
def cancel_subscription(user: UserSession = Depends(get_current_user_required)):
    user_billing = _get_user_billing(user.id)
    user_billing["status"] = "cancelling_at_period_end"
    _save_user_billing(user.id, user_billing)
    return {
        "status": "cancelling_at_period_end",
        "message": "Subscription will not renew after current billing cycle."
    }

@router.post("/code")
def redeem_promo_code(
    req: PromoCodeRequest,
    request: Request,
    user: UserSession = Depends(get_current_user_required)
):
    """
    Validates promotion codes strictly via Stripe Promotion Codes API.
    Requires authentication and enforces rate limiting.
    """
    check_rate_limit(request, "billing_promo", limit=settings.rate_limits.BILLING_PROMO_MAX, window_seconds=settings.rate_limits.BILLING_PROMO_WINDOW_SECONDS)
    stripe_key = settings.STRIPE_SECRET_KEY
    if not stripe_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Promo code redemption requires Stripe billing to be configured."
        )

    try:
        import stripe
        stripe.api_key = stripe_key
        promos = stripe.PromotionCode.list(code=req.code.strip(), active=True, limit=1)
        if promos and promos.data:
            promo = promos.data[0]
            pct = promo.coupon.percent_off if promo.coupon else 0
            return {
                "valid": True,
                "discount_percentage": pct or 0,
                "message": f"Stripe promo code '{req.code}' applied! {pct}% discount granted."
            }
        raise HTTPException(status_code=400, detail="Invalid or expired promo code.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid promo code: {str(e)}")

@router.get("/payments")
def get_payment_history(user: UserSession = Depends(get_current_user_required)):
    with SessionLocal() as db:
        record = db.query(UserBillingModel).filter(UserBillingModel.user_id == user.id).first()
        if record and record.payment_history:
            return {"invoices": record.payment_history}
    return {"invoices": []}

_DEFAULT_FREE_TIER = "free"
_SUBSCRIPTION_CANCELLED_STATUSES = frozenset({"canceled", "unpaid"})
_HANDLED_SUBSCRIPTION_EVENTS = frozenset({"customer.subscription.deleted", "customer.subscription.updated"})


def _resolve_plan_from_stripe_object(db, data_object: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Resolves a DB plan from Stripe subscription/checkout price IDs, falling back to validated metadata tier."""
    plans = get_plans(db)
    price_ids: List[str] = []

    items_data = (data_object.get("items") or {}).get("data") or []
    for item in items_data:
        pid = (item.get("price") or {}).get("id")
        if isinstance(pid, str) and pid:
            price_ids.append(pid)

    line_items_data = (data_object.get("line_items") or {}).get("data") or []
    for item in line_items_data:
        pid = (item.get("price") or {}).get("id")
        if isinstance(pid, str) and pid:
            price_ids.append(pid)

    for pid in price_ids:
        matched = next((p for p in plans if p.get("stripe_price_id") and p.get("stripe_price_id") == pid), None)
        if matched:
            return matched

    metadata_tier = (data_object.get("metadata") or {}).get("tier")
    if isinstance(metadata_tier, str) and metadata_tier.strip():
        return get_plan(db, metadata_tier.strip())
    return None


def _upsert_user_billing_in_tx(
    db,
    user_id: str,
    plan: Optional[Dict[str, Any]] = None,
    status_val: Optional[str] = None,
) -> None:
    """Mutates UserBillingModel inside an active DB transaction without committing prematurely."""
    record = db.query(UserBillingModel).filter(UserBillingModel.user_id == user_id).first()
    if not record:
        base_plan = plan or get_plan(db, _DEFAULT_FREE_TIER) or {"id": _DEFAULT_FREE_TIER, "features": [], "quotas": {}}
        record = UserBillingModel(
            user_id=user_id,
            tier=base_plan["id"],
            status=status_val or "active",
            renewal_date=None,
            payment_method="None",
            features=list(base_plan.get("features") or []),
            quotas=dict(base_plan.get("quotas") or {}),
            payment_history=[],
        )
        db.add(record)
        return

    if plan:
        record.tier = plan["id"]
        record.features = list(plan.get("features") or [])
        record.quotas = dict(plan.get("quotas") or {})
    if status_val:
        record.status = status_val


@router.post("/webhook")
async def stripe_webhook(request: Request, stripe_signature: Optional[str] = Header(None, alias="Stripe-Signature")):
    """
    Handles Stripe subscription and payment webhooks with cryptographic signature verification,
    configurable replay tolerance, and DB-backed atomic event idempotency.
    """
    webhook_secret = settings.STRIPE_WEBHOOK_SECRET
    stripe_key = settings.STRIPE_SECRET_KEY
    if not webhook_secret or not stripe_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Stripe webhook is unconfigured.")

    import stripe
    stripe.api_key = stripe_key
    body = await request.body()

    try:
        event = stripe.Webhook.construct_event(
            body,
            stripe_signature,
            webhook_secret,
            tolerance=settings.billing.STRIPE_WEBHOOK_TOLERANCE_SECONDS,
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Webhook signature verification failed: {str(e)}")

    event_id = event.get("id")
    event_type = event.get("type")
    if not event_id or not isinstance(event_id, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Webhook payload missing event id.")
    if not event_type or not isinstance(event_type, str):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Webhook payload missing event type.")

    data_object = (event.get("data") or {}).get("object") or {}
    metadata = data_object.get("metadata") or {}
    received_at = utc_now_iso()

    with SessionLocal() as db:
        event_record = StripeEventModel(
            event_id=event_id,
            event_type=event_type,
            received_at=received_at,
            processed_at=None,
        )
        try:
            db.add(event_record)
            db.flush()
        except IntegrityError:
            db.rollback()
            return {"status": "duplicate", "event_id": event_id}

        result_status = "processed"
        try:
            if event_type == "checkout.session.completed":
                user_id = data_object.get("client_reference_id") or metadata.get("user_id")
                if user_id:
                    plan = _resolve_plan_from_stripe_object(db, data_object)
                    _upsert_user_billing_in_tx(db, user_id, plan=plan, status_val="active")

            elif event_type in _HANDLED_SUBSCRIPTION_EVENTS:
                status_val = data_object.get("status")
                user_id = metadata.get("user_id")
                if user_id:
                    if event_type == "customer.subscription.deleted" or status_val in _SUBSCRIPTION_CANCELLED_STATUSES:
                        free_plan = get_plan(db, _DEFAULT_FREE_TIER)
                        _upsert_user_billing_in_tx(db, user_id, plan=free_plan, status_val="inactive")
                    else:
                        plan = _resolve_plan_from_stripe_object(db, data_object)
                        _upsert_user_billing_in_tx(db, user_id, plan=plan, status_val=status_val)

            elif event_type == "invoice.payment_failed":
                sub_details_meta = (data_object.get("subscription_details") or {}).get("metadata") or {}
                user_id = metadata.get("user_id") or sub_details_meta.get("user_id")
                if user_id:
                    _upsert_user_billing_in_tx(db, user_id, plan=None, status_val="past_due")

            else:
                result_status = "ignored"

            event_record.processed_at = utc_now_iso()
            db.commit()
        except IntegrityError:
            db.rollback()
            return {"status": "duplicate", "event_id": event_id}
        except Exception:
            db.rollback()
            raise

    return {"status": result_status, "event_id": event_id}

@router.post("/touch")
def touch_session(user: UserSession = Depends(get_current_user_required)):
    return {"status": "refreshed", "timestamp": utc_now_iso()}
