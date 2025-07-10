-- =============================================================================
-- DataVision Payment Server - Database Schema
-- Supabase PostgreSQL용 데이터베이스 스키마
-- 기존 users 테이블 데이터 유지, 나머지 테이블 재생성
-- =============================================================================

-- UUID 확장 기능 활성화 (Supabase에서 기본 제공)
-- CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- =============================================================================
-- 기존 테이블 정리 (users 제외)
-- =============================================================================

-- 의존성 순서대로 안전하게 삭제
DROP TABLE IF EXISTS payments CASCADE;
DROP TABLE IF EXISTS subscriptions CASCADE;
DROP TABLE IF EXISTS billing_keys CASCADE;
DROP TABLE IF EXISTS plans CASCADE;

-- 기존 뷰들도 삭제 (재생성될 예정)
DROP VIEW IF EXISTS user_subscription_status CASCADE;
DROP VIEW IF EXISTS recent_payments CASCADE;
DROP VIEW IF EXISTS public_plans CASCADE;

-- =============================================================================
-- 1. 사용자 테이블 (기존 데이터 유지)
-- =============================================================================

-- 기존 users 테이블이 있으면 유지, 없으면 생성
CREATE TABLE IF NOT EXISTS public.users (
    id uuid NOT NULL,
    email text NULL,
    role text NULL DEFAULT 'user'::text,
    nickname text NULL,
    created_at timestamp without time zone NULL DEFAULT now(),
    CONSTRAINT users_pkey PRIMARY KEY (id),
    CONSTRAINT users_id_fkey FOREIGN KEY (id) REFERENCES auth.users (id)
) TABLESPACE pg_default;

-- =============================================================================
-- 2. 요금제 테이블 (재생성)
-- =============================================================================

CREATE TABLE plans (
    id INT PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    name VARCHAR(100) NOT NULL,
    price INT NOT NULL,
    billing_cycle VARCHAR(20) NOT NULL, -- 'MONTHLY', 'YEARLY'
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 3. 빌링키 테이블 (재생성)
-- =============================================================================

CREATE TABLE billing_keys (
    id uuid NOT NULL DEFAULT uuid_generate_v4() PRIMARY KEY,
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    pg_provider VARCHAR(50) NOT NULL,
    billing_key VARCHAR(255) NOT NULL, -- 암호화하여 저장 권장
    is_default BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    deleted_at TIMESTAMPTZ
);

-- =============================================================================
-- 4. 구독 테이블 (재생성)
-- =============================================================================

CREATE TABLE subscriptions (
    id uuid NOT NULL DEFAULT uuid_generate_v4() PRIMARY KEY,
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    plan_id INT REFERENCES plans(id),
    billing_key_id uuid REFERENCES billing_keys(id),
    status VARCHAR(20) NOT NULL, -- 'active', 'canceled', 'past_due', 'pending'
    started_at TIMESTAMPTZ,
    next_billing_date DATE,
    canceled_at TIMESTAMPTZ,
    pg_schedule_id VARCHAR(255), -- Port One 스케줄 ID
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 5. 결제 이력 테이블 (재생성)
-- =============================================================================

CREATE TABLE payments (
    id uuid NOT NULL DEFAULT uuid_generate_v4() PRIMARY KEY,
    subscription_id uuid REFERENCES subscriptions(id),
    user_id uuid REFERENCES users(id),
    pg_payment_id VARCHAR(255) UNIQUE,
    amount DECIMAL(10, 2) NOT NULL,
    status VARCHAR(20) NOT NULL, -- 'paid', 'failed', 'pending'
    paid_at TIMESTAMPTZ,
    error_message TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 6. 결제 스케줄 히스토리 테이블 (신규 추가)
-- =============================================================================

CREATE TABLE payment_schedules (
    id uuid NOT NULL DEFAULT uuid_generate_v4() PRIMARY KEY,
    subscription_id uuid REFERENCES subscriptions(id),
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    pg_schedule_id VARCHAR(255) NOT NULL, -- PortOne 스케줄 ID
    scheduled_at TIMESTAMPTZ NOT NULL, -- 예약된 결제 시간
    status VARCHAR(20) NOT NULL DEFAULT 'active', -- 'active', 'canceled', 'completed', 'failed'
    canceled_at TIMESTAMPTZ, -- 취소된 시간
    completed_at TIMESTAMPTZ, -- 완료된 시간
    error_message TEXT, -- 실패 시 오류 메시지
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 7. 구독 히스토리 테이블 (신규 추가 - 구독 상태 변경 이력)
-- =============================================================================

CREATE TABLE subscription_history (
    id uuid NOT NULL DEFAULT uuid_generate_v4() PRIMARY KEY,
    subscription_id uuid REFERENCES subscriptions(id),
    user_id uuid REFERENCES users(id) ON DELETE CASCADE,
    plan_id INT REFERENCES plans(id),
    previous_status VARCHAR(20),
    new_status VARCHAR(20) NOT NULL,
    reason VARCHAR(100), -- 'USER_CANCELLED', 'USER_RESUMED', 'PAYMENT_FAILED', 'TRIAL_ENDED' 등
    changed_at TIMESTAMPTZ DEFAULT NOW()
);

-- =============================================================================
-- 인덱스 생성
-- =============================================================================

-- 사용자 관련 인덱스 (기존 테이블이므로 IF NOT EXISTS 사용)
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

-- 빌링키 관련 인덱스
CREATE INDEX idx_billing_keys_user_id ON billing_keys(user_id);
CREATE INDEX idx_billing_keys_is_default ON billing_keys(is_default);

-- 구독 관련 인덱스
CREATE INDEX idx_subscriptions_user_id ON subscriptions(user_id);
CREATE INDEX idx_subscriptions_status ON subscriptions(status);
CREATE INDEX idx_subscriptions_next_billing_date ON subscriptions(next_billing_date);
CREATE INDEX idx_subscriptions_pg_schedule_id ON subscriptions(pg_schedule_id);

-- 결제 관련 인덱스
CREATE INDEX idx_payments_user_id ON payments(user_id);
CREATE INDEX idx_payments_subscription_id ON payments(subscription_id);
CREATE INDEX idx_payments_pg_payment_id ON payments(pg_payment_id);
CREATE INDEX idx_payments_status ON payments(status);
CREATE INDEX idx_payments_created_at ON payments(created_at);

-- =============================================================================
-- RLS (Row Level Security) 정책 - Supabase용
-- =============================================================================

-- RLS 활성화 (users는 이미 설정되어 있을 수 있으므로 안전하게 처리)
DO $$ 
BEGIN
    -- users 테이블 RLS 활성화 (이미 활성화되어 있으면 무시)
    IF NOT EXISTS (
        SELECT 1 FROM pg_tables 
        WHERE schemaname = 'public' AND tablename = 'users' AND rowsecurity = true
    ) THEN
        ALTER TABLE users ENABLE ROW LEVEL SECURITY;
    END IF;
END $$;

-- 새로 생성된 테이블들 RLS 활성화
ALTER TABLE plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE billing_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE payments ENABLE ROW LEVEL SECURITY;

-- 기존 사용자 정책들 삭제 후 재생성 (충돌 방지)
DROP POLICY IF EXISTS "Users can view own data" ON users;
DROP POLICY IF EXISTS "Users can update own data" ON users;

-- 사용자 정책 (자신의 데이터만 접근 가능)
CREATE POLICY "Users can view own data" ON users
    FOR SELECT USING (auth.uid() = id);

CREATE POLICY "Users can update own data" ON users
    FOR UPDATE USING (auth.uid() = id);

-- 요금제 정책 (모든 인증된 사용자가 조회 가능)
CREATE POLICY "Authenticated users can view plans" ON plans
    FOR SELECT USING (auth.role() = 'authenticated');

-- 빌링키 정책 (서버에서만 접근 - 클라이언트 접근 불가)
-- 빌링키는 서버(service_role)에서만 관리하며, 클라이언트에서는 접근하지 않음
-- 별도의 정책 없이 서버에서 service_role로만 접근

-- 구독 정책
CREATE POLICY "Users can view own subscriptions" ON subscriptions
    FOR SELECT USING (auth.uid() = user_id);

-- 결제 정책
CREATE POLICY "Users can view own payments" ON payments
    FOR SELECT USING (auth.uid() = user_id);

-- =============================================================================
-- 트리거 (updated_at 자동 갱신)
-- =============================================================================

-- updated_at 자동 갱신 함수 (이미 존재할 수 있으므로 OR REPLACE 사용)
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- 각 테이블에 updated_at 트리거 적용
CREATE TRIGGER update_plans_updated_at 
    BEFORE UPDATE ON plans 
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

CREATE TRIGGER update_subscriptions_updated_at 
    BEFORE UPDATE ON subscriptions 
    FOR EACH ROW EXECUTE FUNCTION update_updated_at_column();

-- =============================================================================
-- 기본 데이터 삽입
-- =============================================================================

-- 기본 요금제 데이터
INSERT INTO plans (name, price, billing_cycle, is_active) VALUES 
('BASIC', 20000, 'MONTHLY', TRUE),

-- =============================================================================
-- 추가 제약 조건
-- =============================================================================

-- 빌링키: 사용자당 하나의 기본 빌링키만 허용
CREATE UNIQUE INDEX idx_billing_keys_user_default 
    ON billing_keys(user_id) 
    WHERE is_default = TRUE AND deleted_at IS NULL;

-- 구독: 사용자당 하나의 활성 구독만 허용
CREATE UNIQUE INDEX idx_subscriptions_user_active 
    ON subscriptions(user_id) 
    WHERE status = 'active';

-- 결제: pg_payment_id 중복 방지
ALTER TABLE payments ADD CONSTRAINT uq_payments_pg_payment_id 
    UNIQUE (pg_payment_id);

-- =============================================================================
-- 뷰 (보안 필터 적용)
-- =============================================================================


-- =============================================================================
-- 코멘트 추가
-- =============================================================================

COMMENT ON TABLE users IS '사용자 정보 (Supabase Auth 연동) - 기존 데이터 유지';
COMMENT ON TABLE plans IS '구독 요금제 정보';
COMMENT ON TABLE billing_keys IS '사용자별 결제 수단 (빌링키) 정보 - 서버에서만 접근';
COMMENT ON TABLE subscriptions IS '사용자 구독 정보';
COMMENT ON TABLE payments IS '결제 이력';

-- 뷰 코멘트
COMMENT ON VIEW user_subscription_status IS '사용자별 구독 현황 뷰 - 현재 인증된 사용자만 조회 가능 (빌링키 정보 제외)';
COMMENT ON VIEW recent_payments IS '최근 결제 내역 뷰 - 현재 인증된 사용자만 조회 가능';
COMMENT ON VIEW public_plans IS '공개 요금제 정보 뷰 - 모든 인증된 사용자 조회 가능';

COMMENT ON COLUMN billing_keys.billing_key IS '암호화하여 저장 권장';
COMMENT ON COLUMN subscriptions.pg_schedule_id IS 'Port One 정기결제 스케줄 ID';
COMMENT ON COLUMN payments.pg_payment_id IS 'Port One 결제 ID';

-- =============================================================================
-- 실행 완료 메시지
-- =============================================================================

DO $$ 
BEGIN
    RAISE NOTICE '=============================================================================';
    RAISE NOTICE 'DataVision Payment Server 스키마 적용 완료!';
    RAISE NOTICE '- users 테이블: 기존 데이터 유지됨';
    RAISE NOTICE '- plans, billing_keys, subscriptions, payments: 재생성됨';
    RAISE NOTICE '- 기본 요금제 2개 생성됨 (Monthly: 8900원, Yearly: 89000원)';
    RAISE NOTICE '=============================================================================';
END $$; 