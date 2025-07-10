"""
Enhanced Subscription Lifecycle Service
Implements proper state management and separation of concerns
"""
from typing import Dict, Any, Optional
from datetime import datetime, timedelta, timezone
import logging
import database as db

logger = logging.getLogger(__name__)

class SubscriptionLifecycleService:
    """Manages subscription state transitions and lifecycle events"""
    
    def __init__(self, payment_service, entitlement_service):
        self.payment_service = payment_service
        self.entitlement_service = entitlement_service
    
    def handle_payment_success(self, subscription_id: str, payment_info: Dict[str, Any]) -> None:
        """Handle successful payment - update periods and entitlements"""
        subscription = db.get_subscription_by_id(subscription_id)
        if not subscription:
            logger.error(f"Subscription not found: {subscription_id}")
            return
        
        # Update subscription period
        next_period_start = datetime.now(timezone.utc)
        next_period_end = next_period_start + timedelta(days=30)  # Or based on plan
        
        db.execute_query("""
            UPDATE subscriptions 
            SET 
                current_period_start = %s,
                current_period_end = %s,
                next_billing_date = %s,
                status = CASE 
                    WHEN status = 'past_due' THEN 'active'
                    ELSE status 
                END,
                retry_count = 0,
                next_retry_at = NULL
            WHERE id = %s
        """, (next_period_start, next_period_end, next_period_end.date(), subscription_id))
        
        # Extend entitlement
        self.entitlement_service.extend_entitlement(
            subscription_id=subscription_id,
            new_expires_at=next_period_end
        )
        
        # Log state change if needed
        if subscription['status'] == 'past_due':
            db.execute_query("""
                SELECT transition_subscription_state(%s, 'active', 'PAYMENT_SUCCESS')
            """, (subscription_id,))
    
    def handle_payment_failure(self, subscription_id: str, error_info: Dict[str, Any]) -> None:
        """Handle failed payment - implement grace period logic"""
        subscription = db.get_subscription_by_id(subscription_id)
        if not subscription:
            logger.error(f"Subscription not found: {subscription_id}")
            return
        
        retry_count = subscription.get('retry_count', 0)
        
        # Determine grace period based on retry count
        if retry_count == 0:
            grace_days = 3
        elif retry_count < 3:
            grace_days = 1
        else:
            grace_days = 0  # Final attempt
        
        # Use the database function
        db.execute_query("""
            SELECT handle_payment_failure(%s, %s)
        """, (subscription_id, grace_days))
        
        # Schedule retry if within grace period
        if grace_days > 0:
            next_retry = datetime.now(timezone.utc) + timedelta(days=1)
            self.payment_service.schedule_retry_payment(
                subscription_id=subscription_id,
                retry_at=next_retry
            )
    
    def check_subscription_access(self, user_id: str) -> Dict[str, Any]:
        """
        Check user's access based on entitlements, not subscription status
        This is the key to proper separation of concerns
        """
        # Primary check: Active entitlement
        active_entitlement = db.get_user_active_entitlement(user_id)
        
        if active_entitlement:
            return {
                "has_access": True,
                "plan_id": active_entitlement['plan_id'],
                "expires_at": active_entitlement['expires_at'],
                "is_trial": active_entitlement.get('source') == 'trial',
                "in_grace_period": active_entitlement.get('metadata', {}).get('grace_period', False)
            }
        
        return {
            "has_access": False,
            "plan_id": None,
            "expires_at": None,
            "is_trial": False,
            "in_grace_period": False
        }
    
    def cancel_subscription(self, subscription_id: str, reason: str = 'user_request') -> Dict[str, Any]:
        """
        Cancel subscription but maintain access until period end
        This is a key difference from payment-centric systems
        """
        subscription = db.get_subscription_by_id(subscription_id)
        if not subscription:
            raise ValueError("Subscription not found")
        
        # Cancel future payments
        if subscription.get('pg_schedule_id'):
            self.payment_service.cancel_payment_schedule(subscription['pg_schedule_id'])
        
        # Transition state
        db.execute_query("""
            SELECT transition_subscription_state(%s, 'canceled', %s)
        """, (subscription_id, reason))
        
        # Important: Don't revoke access immediately
        # User keeps access until current_period_end or entitlement expires
        
        return {
            "success": True,
            "message": "Subscription canceled. You will maintain access until the end of your current billing period.",
            "access_until": subscription.get('current_period_end') or subscription.get('next_billing_date')
        }
    
    def run_maintenance_tasks(self) -> Dict[str, int]:
        """Run periodic maintenance tasks"""
        results = {}
        
        # Expire past due subscriptions
        expired_count = db.execute_query("""
            SELECT expire_past_due_subscriptions()
        """)[0][0]
        results['expired_subscriptions'] = expired_count
        
        # Update billing periods
        updated_count = db.execute_query("""
            SELECT update_subscription_periods()
        """)[0][0]
        results['updated_periods'] = updated_count
        
        return results