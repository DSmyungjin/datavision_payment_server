# DataVision Payment Server

FastAPI 기반의 정기결제 서비스로, Port One과 Supabase를 사용합니다.

## 주요 기능

- 신규 사용자 14일 무료 트라이얼
- 기존 사용자 즉시 결제 + 정기 결제
- 빌링키 기반 자동 결제
- 웹훅을 통한 결제 상태 동기화
- JWT 기반 사용자 인증

## 기술 스택

- **Backend**: FastAPI (Python)
- **Database**: Supabase (PostgreSQL)
- **Payment**: Port One
- **Authentication**: Supabase Auth + JWT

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
# Port One (결제 서비스) 설정
PORTONE_V2_API_KEY_SECRET=your_portone_api_secret_here

# Supabase 설정
SUPABASE_URL=https://your-project-id.supabase.co
SUPABASE_ANON_KEY=your_supabase_anon_key_here

# JWT 설정 (Supabase Auth용)
SUPABASE_JWT_SECRET=your_supabase_jwt_secret_here

# 애플리케이션 설정
ENVIRONMENT=development
```

### 5. 데이터베이스 설정

Supabase 프로젝트에서 `database_schema.sql` 파일의 내용을 실행하여 테이블을 생성하세요.

## API 엔드포인트

### 인증

- `GET /api/auth/me` - 현재 사용자 정보 조회 (JWT 테스트용)

### 결제

- `POST /api/billings` - 빌링키 기반 자동 결제 처리
- `POST /api/payment/complete` - 결제 완료 처리
- `POST /api/payment/webhook` - Port One 웹훅 수신

### 스케줄 관리

- `POST /api/payment-schedule/cancel` - 결제 예약 취소

## 데이터베이스 스키마

### 주요 테이블

1. **plans** - 요금제 정보
2. **users** - 사용자 정보 (Supabase Auth 연동)
3. **billing_keys** - 사용자별 빌링키 정보
4. **subscriptions** - 구독 정보
5. **payments** - 결제 이력

### 결제 플로우

#### 신규 사용자 (트라이얼)
1. 빌링키 등록
2. 14일 후 첫 결제 예약
3. 구독 상태: `pending`
4. 14일 후 자동 결제 시도
5. 성공 시 구독 상태: `active`

#### 기존 사용자
1. 빌링키 등록
2. 즉시 결제 실행
3. 구독 상태: `active`
4. 1개월 후 정기 결제 예약

## 개발 및 실행

### 개발 서버 실행

```bash
uvicorn main:app --reload --port 8000
```

### API 테스트

```bash
# 건강 상태 확인
curl http://localhost:8000/api/auth/me

# 빌링키 결제 (JWT 토큰 필요)
curl -X POST http://localhost:8000/api/billings \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -d '{"billingKey": "billing_key_example"}'
```

## 보안 고려사항

1. **빌링키 암호화**: `billing_keys` 테이블의 `billing_key` 필드는 암호화하여 저장해야 합니다.
2. **JWT 검증**: Supabase JWT Secret을 사용하여 토큰을 검증합니다.
3. **웹훅 검증**: Port One 웹훅의 서명을 검증합니다.

## 환경별 배포

### Development
- CORS 설정: `http://localhost:3001` 허용
- 디버그 로그 활성화

### Production
- HTTPS 필수
- 적절한 CORS 설정
- 로그 레벨 조정
- 데이터베이스 연결 풀 최적화

## 주요 설정값

```python
SUBSCRIPTION_AMOUNT = 8900  # 월간 구독료 (원)
SUBSCRIPTION_CURRENCY = "KRW"
SUBSCRIPTION_ORDER_NAME = "월간 이용권 정기결제"
DEFAULT_PAYMENT_HOUR = 10  # 정기 결제 시간 (오전 10시)
TRIAL_PERIOD_POLICY = {"trial": 14}  # 트라이얼 기간 (일)
```

## 트러블슈팅

### 일반적인 문제

1. **Supabase 연결 오류**
   - `SUPABASE_URL`과 `SUPABASE_ANON_KEY` 확인
   - 네트워크 연결 상태 확인

2. **JWT 토큰 검증 실패**
   - `SUPABASE_JWT_SECRET` 확인
   - 토큰 만료 시간 확인

3. **Port One 결제 실패**
   - `PORTONE_V2_API_KEY_SECRET` 확인
   - 빌링키 상태 확인

## 라이센스

이 프로젝트는 비공개 라이센스입니다.
