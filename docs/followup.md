# Followup Tasks

## Entitlement Management Improvements

### Current Status (2025-01-17)
- ✅ Successfully added async mode compatibility
- ✅ Fixed JWT authentication (removed quotes from .env file)
- ✅ Simplified entitlement management - removed `is_active` column
- ✅ Changed to single entitlement per user with UPSERT logic
- ✅ Deployed locally with Docker in async mode

### Completed Tasks
1. ✅ Made main_async.py compatible with main.py API interface
2. ✅ Fixed JWT authentication issues
3. ✅ Simplified user_entitlements to use user_id as unique constraint
4. ✅ Updated all entitlement functions to use UPSERT pattern
5. ✅ Fixed trial to paid transition to preserve remaining days
6. ✅ Created local deployment script (deploy-local.sh)

### Latest Changes

#### Database Simplification
Instead of complex `is_active` logic, now using simple approach:
- One entitlement per user (user_id is UNIQUE)
- Access control based on `expires_at` date only
- UPSERT pattern for all entitlement updates

#### Migration Files Created
- `/migrations/simplify_user_entitlements.sql` - Main migration
- `/migrations/rollback_simplify_user_entitlements.sql` - Rollback script

#### Code Changes
- `get_user_active_entitlement()` - Simple single record lookup
- `create_user_entitlement()` - UPSERT with on_conflict='user_id'
- Removed all cleanup functions for duplicate entitlements
- Simplified plan change logic

### Pending Database Migration
**IMPORTANT**: The migration has NOT been applied to production yet!

To apply the migration:
```bash
# Review the migration first
cat migrations/simplify_user_entitlements.sql

# Apply to production (be careful!)
psql $DATABASE_URL < migrations/simplify_user_entitlements.sql
```

### Local Development
Run locally with async mode:
```bash
./deploy-local.sh --async
```

Uses `.env.development` for configuration.

### Notes
- The new system maintains one entitlement per user
- Access is controlled purely by expiration date
- Much simpler code with better performance
- No more complex trigger or partial indexes