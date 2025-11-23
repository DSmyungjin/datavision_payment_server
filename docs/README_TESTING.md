# DataVision Payment Server Testing Guide

## 아키텍처 개선 사항

### 1. 클린 아키텍처 적용
- **services/**: 비즈니스 로직을 담당하는 서비스 계층
  - `subscription_service.py`: 구독 관련 비즈니스 로직
  - `payment_service.py`: 결제 처리 비즈니스 로직
  - `billing_key_service.py`: 빌링키 관리 비즈니스 로직
  - `webhook_service.py`: 웹훅 처리 비즈니스 로직

- **main_refactored.py**: API 엔드포인트만 담당 (비즈니스 로직 제거)
- **config.py**: 설정 및 환경 변수 관리

### 2. BDD(Behavior Driven Development) 테스트 구조

각 테스트는 Given-When-Then 패턴을 따릅니다:

```python
def test_given_[context]_when_[action]_then_[expected_result](self):
    # Given: 테스트 전제 조건 설정
    # When: 테스트할 동작 실행
    # Then: 예상 결과 검증
```

## 테스트 실행 방법

### 1. 의존성 설치
```bash
pip install -r requirements-test.txt
```

### 2. 전체 테스트 실행
```bash
pytest
```

### 3. 특정 테스트 파일 실행
```bash
# 구독 서비스 테스트만
pytest tests/test_subscription_service.py

# 결제 서비스 테스트만
pytest tests/test_payment_service.py
```

### 4. 커버리지 확인
```bash
pytest --cov=services --cov-report=html
```

### 5. 특정 테스트 클래스/메서드 실행
```bash
# 특정 클래스
pytest tests/test_subscription_service.py::TestSubscriptionService::TestProcessBillingKeyPayment

# 특정 메서드
pytest tests/test_subscription_service.py::TestSubscriptionService::TestProcessBillingKeyPayment::test_given_new_user_with_trial_plan_when_process_payment_then_start_trial
```

## 테스트 구조

### 1. 단위 테스트 (Unit Tests)
- `test_subscription_service.py`: 구독 서비스 로직
- `test_payment_service.py`: 결제 처리 로직
- `test_billing_key_service.py`: 빌링키 관리 로직
- `test_webhook_service.py`: 웹훅 처리 로직

### 2. 통합 테스트 (Integration Tests)
- `test_api_integration.py`: API 엔드포인트 통합 테스트

### 3. Fixture 구조 (`conftest.py`)
- `mock_portone_client`: Mock PortOne 클라이언트
- `payment_service`, `billing_key_service`, `subscription_service`: 서비스 인스턴스
- `sample_user`, `sample_plan`, `sample_subscription`: 테스트용 데이터

## 주요 테스트 시나리오

### 구독 관리
1. 신규 사용자 트라이얼 시작
2. 기존 사용자 즉시 결제
3. 활성 구독 빌링키 변경
4. 구독 취소 및 재개

### 결제 처리
1. 결제 예약 생성 (트라이얼/정기)
2. 즉시 결제 처리
3. 결제 예약 취소
4. 결제 정보 조회

### 빌링키 관리
1. 빌링키 저장/삭제
2. 활성 구독 체크
3. 스케줄 정리

### 웹훅 처리
1. 결제 성공/실패 이벤트
2. 다음 결제 자동 예약
3. 웹훅 검증

## 애플리케이션 실행

### 기존 방식 (main.py)
```bash
uvicorn main:app --reload
```

### 리팩토링된 방식 (main_refactored.py)
```bash
uvicorn main_refactored:app --reload
```

## 마이그레이션 가이드

1. 모든 테스트가 통과하는지 확인
2. `main_refactored.py`를 `main.py`로 교체
3. 서비스 계층이 올바르게 임포트되는지 확인
4. 환경 변수가 `config.py`를 통해 관리되는지 확인