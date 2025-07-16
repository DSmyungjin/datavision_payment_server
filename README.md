# DataVision Payment Server

FastAPI 기반의 구독 결제 서비스로, PortOne과 Supabase를 사용하여 엔터프라이즈급 결제 시스템을 구현합니다.

## Architecture Overview

```mermaid
graph TB
    subgraph "Client Layer"
        WEB[Web Frontend<br/>React/Next.js]
        MOBILE[Mobile App]
    end

    subgraph "AWS App Runner"
        subgraph "FastAPI Application"
            MAIN[main.py<br/>FastAPI App]
            
            subgraph "API Endpoints"
                HEALTH[/health]
                PLANS[/api/plans]
                BILLING[/api/billings]
                SUB_STATUS[/api/subscription/status]
                SUB_CANCEL[/api/subscription/cancel]
                SUB_RESUME[/api/subscription/resume]
                BK_DELETE[/api/billing-keys/{id}]
                WEBHOOK[/api/payment/webhook]
                PS_CANCEL[/api/payment-schedule/cancel]
            end

            subgraph "Service Layer"
                SS[SubscriptionService]
                PS[PaymentService]
                BKS[BillingKeyService]
                WS[WebhookService]
            end

            subgraph "Configuration"
                CONFIG[config.py<br/>Environment Variables]
            end

            JWT[JWT Authentication<br/>Supabase JWT]
        end

        DB_MODULE[database.py<br/>Database Module]
    end

    subgraph "External Services"
        subgraph "Supabase"
            SUPABASE_AUTH[Supabase Auth<br/>JWT Verification]
            SUPABASE_DB[(Supabase DB<br/>PostgreSQL)]
        end

        subgraph "PortOne"
            PORTONE_API[PortOne API<br/>Payment Gateway]
            PORTONE_WH[PortOne<br/>Webhook Events]
        end
    end

    subgraph "AWS Infrastructure"
        ECR[Amazon ECR<br/>Container Registry]
        CW[CloudWatch<br/>Logs & Monitoring]
    end

    %% Client connections
    WEB --> MAIN
    MOBILE --> MAIN

    %% Authentication flow
    MAIN --> JWT
    JWT --> SUPABASE_AUTH

    %% API to Service mapping
    PLANS --> DB_MODULE
    BILLING --> SS
    SUB_STATUS --> SS
    SUB_CANCEL --> SS
    SUB_RESUME --> SS
    BK_DELETE --> BKS
    WEBHOOK --> WS
    PS_CANCEL --> PS

    %% Service dependencies
    SS --> PS
    SS --> BKS
    SS --> DB_MODULE
    PS --> DB_MODULE
    BKS --> DB_MODULE
    WS --> PS
    WS --> DB_MODULE

    %% External service connections
    PS --> PORTONE_API
    BKS --> PORTONE_API
    PORTONE_WH --> WEBHOOK
    DB_MODULE --> SUPABASE_DB

    %% Configuration
    CONFIG --> MAIN
    CONFIG --> SS
    CONFIG --> PS
    CONFIG --> BKS
    CONFIG --> WS

    %% AWS connections
    ECR --> |Docker Image| MAIN
    MAIN --> |Logs| CW

    %% Styling
    classDef api fill:#e1f5fe,stroke:#01579b,stroke-width:2px
    classDef service fill:#fff3e0,stroke:#e65100,stroke-width:2px
    classDef external fill:#f3e5f5,stroke:#4a148c,stroke-width:2px
    classDef aws fill:#fff8e1,stroke:#f57f17,stroke-width:2px
    classDef config fill:#e8f5e9,stroke:#1b5e20,stroke-width:2px

    class HEALTH,PLANS,BILLING,SUB_STATUS,SUB_CANCEL,SUB_RESUME,BK_DELETE,WEBHOOK,PS_CANCEL api
    class SS,PS,BKS,WS service
    class SUPABASE_AUTH,SUPABASE_DB,PORTONE_API,PORTONE_WH external
    class ECR,CW aws
    class CONFIG config
```

## 🚀 주요 기능

### 구독 관리
- 신규 사용자 14일 무료 트라이얼 (FREE 플랜)
- 기존 사용자 즉시 결제 + 정기 결제
- 구독 취소 및 재개 기능
- Grace Period를 통한 결제 실패 처리

### 결제 처리
- PortOne 빌링키 기반 자동 결제
- 웹훅을 통한 실시간 결제 상태 동기화
- 결제 실패 시 자동 재시도
- 다중 결제 수단 관리

### 권한 관리
- Entitlement 기반 접근 제어
- 구독 상태와 독립적인 권한 관리
- 유연한 Grace Period 정책

## 🏗️ 아키텍처

### 기술 스택
- **Backend**: FastAPI (Python 3.11+)
- **Database**: Supabase (PostgreSQL)
- **Payment Gateway**: PortOne v2
- **Authentication**: Supabase Auth + JWT
- **Architecture Pattern**: Clean Architecture with Service Layer

### 핵심 설계 원칙
1. **관심사의 분리**: 구독, 결제, 권한을 독립적으로 관리
2. **이벤트 소싱**: 모든 상태 변경을 기록
3. **Entitlement 중심**: 사용자 접근은 entitlement로 제어
4. **우아한 실패 처리**: Grace Period와 재시도 메커니즘

## 설치 및 설정

### 1. 프로젝트 클론

```bash
git clone <repository-url>
cd datavision_payment_server
```

### 2. 가상환경 설정

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
```

### 3. 의존성 설치

```bash
pip install -e .
```

### 4. 환경 변수 설정

`.env` 파일을 생성하고 다음 변수들을 설정하세요:

```env
# PortOne (결제 서비스) 설정
PORTONE_V2_API_KEY_SECRET=your_portone_api_secret_here
PORTONE_WEBHOOK_SECRET=your_webhook_secret_here

# Supabase 설정
SUPABASE_URL=https://your-project-id.supabase.co
SUPABASE_ANON_KEY=your_supabase_anon_key_here
SUPABASE_SERVICE_ROLE_KEY=your_service_role_key_here

# JWT 설정 (Supabase Auth용)
SUPABASE_JWT_SECRET=your_supabase_jwt_secret_here

# 애플리케이션 설정
ENVIRONMENT=development
CORS_ALLOWED_ORIGINS=http://localhost:3000,http://localhost:3001
```

### 5. 데이터베이스 설정

Supabase 프로젝트에서 `database_schema.sql` 파일의 내용을 실행하여 테이블을 생성하세요.

## 📡 API 엔드포인트

### 요금제 관리
- `GET /api/plans` - 사용 가능한 요금제 목록 조회

### 구독 관리
- `GET /api/subscription/status` - 현재 구독 상태 조회
- `POST /api/subscription/cancel` - 구독 취소
- `POST /api/subscription/resume` - 취소된 구독 재개

### 결제 처리
- `POST /api/billings` - 빌링키 기반 구독 시작/재개
  ```json
  {
    "billingKey": "test-billing-key",
    "planId": 1
  }
  ```
- `DELETE /api/billing-keys/{billing_key_id}` - 빌링키 삭제

### 웹훅
- `POST /api/payment/webhook` - PortOne 웹훅 수신

### 결제 스케줄
- `POST /api/payment-schedule/cancel` - 결제 예약 취소
  ```json
  {
    "scheduleId": "schedule-id"
  }
  ```

## 💾 데이터베이스 스키마

### 핵심 테이블

#### 사용자 및 권한
- **users** - 사용자 정보 (Supabase Auth 연동)
- **user_entitlements** - 사용자 권한 정보 (접근 제어의 핵심)
  - 구독과 독립적으로 사용자 접근 권한 관리
  - Grace Period 지원

#### 구독 관리
- **plans** - 요금제 정보 (FREE, BASIC 등)
- **subscriptions** - 구독 정보
  - 상태: `trial`, `active`, `past_due`, `canceled`, `expired`
  - 결제 주기 및 재시도 정보 포함
- **subscription_history** - 구독 상태 변경 이력

#### 결제 처리
- **billing_keys** - 사용자별 결제 수단
- **payments** - 결제 이력
- **payment_schedules_history** - 결제 예약 이력

### 🔄 구독 라이프사이클

#### 1. 신규 사용자 플로우
```
사용자 가입 → FREE 플랜 Entitlement (14일) → 
빌링키 등록 → 14일 후 첫 결제 예약 → 
결제 성공 시 구독 active + Entitlement 연장
```

#### 2. 결제 실패 처리
```
결제 실패 → 구독 상태 past_due → 
Grace Period 부여 (3일) → 
재시도 → 실패 시 expired
```

#### 3. 구독 취소/재개
```
취소 요청 → 구독 canceled (즉시) → 
Entitlement는 기간 종료까지 유지 → 
재개 시 새로운 결제 예약
```

## 개발 및 실행

### 개발 서버 실행

```bash
# 리팩토링된 버전 실행
uvicorn main_refactored:app --reload --port 8000

# 또는 기존 버전
uvicorn main:app --reload --port 8000
```

### 테스트 실행

```bash
# 모든 테스트 실행
pytest

# 특정 테스트 파일 실행
pytest tests/test_subscription_service.py -v

# 커버리지 리포트
pytest --cov=services --cov-report=html
```

### API 테스트 예제

```bash
# 구독 상태 확인 (JWT 토큰 필요)
curl http://localhost:8000/api/subscription/status \
  -H "Authorization: Bearer YOUR_JWT_TOKEN"

# 빌링키로 구독 시작
curl -X POST http://localhost:8000/api/billings \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -d '{"billingKey": "test-billing-key", "planId": 1}'
```

## 🔒 보안 고려사항

1. **빌링키 암호화**: `billing_keys` 테이블의 `billing_key` 필드는 암호화하여 저장 권장
2. **JWT 검증**: Supabase JWT Secret을 사용하여 모든 요청 검증
3. **웹훅 검증**: PortOne 웹훅 서명 검증 필수
4. **RLS 정책**: 모든 테이블에 Row Level Security 활성화
5. **Service Role Key**: 서버에서만 사용, 절대 클라이언트 노출 금지

## 🆕 최근 추가된 기능 (Supabase)

### 데이터베이스 개선사항
1. **구독 라이프사이클 필드 추가**
   - `current_period_start`, `current_period_end` - 현재 결제 주기 관리
   - `grace_period_end` - 결제 실패 시 유예 기간
   - `cancellation_reason` - 취소 사유 추적

2. **Entitlement 메타데이터**
   - `metadata` JSONB 필드 - 추가 권한 정보 저장
   - `source` 필드 - 권한 부여 출처 (subscription, promotion 등)

3. **상태 전환 함수**
   - `transition_subscription_state()` - 구독 상태 안전한 전환
   - `handle_payment_failure()` - 결제 실패 시 Grace Period 처리
   - `expire_past_due_subscriptions()` - 만료된 구독 자동 처리
   - `update_subscription_periods()` - 구독 기간 자동 업데이트

4. **보안 개선**
   - 3개의 SECURITY DEFINER 뷰 제거 (보안 취약점 해결)
   - RLS 정책 필요 테이블 식별

5. **성능 최적화**
   - 인덱스 추가: `idx_subscriptions_period_end`, `idx_user_entitlements_active`

## 환경별 배포

### Development
- CORS 설정: `http://localhost:3001` 허용
- 디버그 로그 활성화

### Production
- HTTPS 필수
- 적절한 CORS 설정
- 로그 레벨 조정
- 데이터베이스 연결 풀 최적화

## ⚙️ 프로젝트 구조

```
datavision_payment_server/
├── services/                    # 비즈니스 로직 (Clean Architecture)
│   ├── subscription_service.py  # 구독 관리
│   ├── payment_service.py       # 결제 처리
│   ├── billing_key_service.py   # 빌링키 관리
│   └── webhook_service.py       # 웹훅 처리
├── tests/                       # 테스트 코드
│   ├── test_*.py               # 단위 테스트
│   └── test_api_integration.py  # 통합 테스트
├── main_refactored.py          # FastAPI 앱 (리팩토링 버전)
├── database.py                 # 데이터베이스 액세스 레이어
└── config.py                   # 설정 관리
```

## 🔧 트러블슈팅

### 일반적인 문제

1. **401 Unauthorized 오류**
   - JWT 토큰이 올바른지 확인
   - `SUPABASE_JWT_SECRET` 환경변수 확인
   - 토큰 만료 여부 확인

2. **구독 상태 404 오류**
   - 사용자의 entitlement 확인
   - FREE 플랜 만료 여부 확인

3. **구독 재개 실패**
   - 취소된 구독의 빌링키 존재 여부 확인
   - 결제 스케줄 생성 로그 확인

4. **웹훅 처리 실패**
   - 웹훅 서명 검증 확인
   - Payment ID 형식 확인 (시스템에서 생성한 ID인지)

### 디버깅 팁

```bash
# 로그 확인
tail -f logs/app.log

# 데이터베이스 상태 확인
psql $DATABASE_URL -c "SELECT * FROM subscriptions WHERE user_id='USER_ID';"

# 웹훅 테스트
curl -X POST http://localhost:8000/api/payment/webhook \
  -H "X-Webhook-Signature: test-signature" \
  -d '{"payment_id": "test-payment", "status": "PAID"}'
```

## 📚 추가 문서

- [PortOne API 문서](https://developers.portone.io/)
- [Supabase 문서](https://supabase.io/docs)
- [FastAPI 문서](https://fastapi.tiangolo.com/)

## 라이센스

이 프로젝트는 비공개 라이센스입니다.
