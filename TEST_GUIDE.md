# 데이터베이스 함수 테스트 가이드

이 가이드는 `database.py`의 모든 함수들을 테스트하는 방법을 설명합니다.

## 🚀 빠른 시작

### 1. 테스트 환경 설정

```bash
# 의존성 설치
uv sync

# 환경 변수 설정 (.env 파일)
SUPABASE_URL=your_supabase_url
SUPABASE_ANON_KEY=your_supabase_key
```

### 2. 단위 테스트 실행

```bash
# 기본 테스트 실행
pytest test_database.py -v

# 커버리지 포함 테스트
pytest test_database.py --cov=database --cov-report=html

# 특정 테스트 클래스만 실행
pytest test_database.py::TestTrialHistory -v

# 통합 테스트 제외하고 실행
pytest test_database.py -m "not integration" -v
```

### 3. 수동 테스트 실행

```bash
# 전체 수동 테스트
python manual_test_database.py

# 대화형 테스트 (특정 기능만 선택)
python manual_test_database.py --interactive
```

## 📊 테스트 종류

### 1. 단위 테스트 (Mock 기반)
- **파일**: `test_database.py`
- **특징**: Supabase API를 모킹하여 빠른 테스트
- **목적**: 각 함수의 로직과 예외 처리 검증

```bash
# 단위 테스트만 실행
pytest test_database.py -m "not integration"
```

### 2. 통합 테스트 (실제 DB 연결)
- **파일**: `test_database.py` (integration 마커)
- **특징**: 실제 Supabase DB와 연결하여 테스트
- **목적**: 전체 플로우와 실제 데이터 처리 검증

```bash
# 통합 테스트 실행 (환경변수 필요)
RUN_INTEGRATION_TESTS=1 pytest test_database.py::TestIntegration -v
```

### 3. 수동 테스트
- **파일**: `manual_test_database.py`
- **특징**: 실제 DB와 연결하여 수동으로 각 기능 테스트
- **목적**: 실제 환경에서의 동작 확인

## 🔍 테스트 대상 함수들

### 사용자 트라이얼 이력 관리
- ✅ `check_user_trial_history()`: 트라이얼 사용 이력 확인
- ✅ `mark_user_trial_used()`: 트라이얼 사용 이력 기록
- ✅ `get_user_payment_history()`: 사용자 결제 히스토리 조회

### 결제 스케줄 관리
- ✅ `save_trial_schedule_to_db()`: 트라이얼 결제 예약 저장
- ✅ `save_recurring_schedule_to_db()`: 정기 결제 예약 저장
- ✅ `update_schedule_status()`: 결제 스케줄 상태 업데이트
- ✅ `get_active_schedules_by_user()`: 활성 스케줄 조회

### 구독 정보 관리
- ✅ `create_subscription()`: 새 구독 생성
- ✅ `get_user_subscription_info()`: 구독 정보 조회
- ✅ `update_subscription_status()`: 구독 상태 업데이트

### 결제 이력 관리
- ✅ `save_payment_record()`: 결제 기록 저장
- ✅ `update_payment_status()`: 결제 상태 업데이트

### 웹훅 처리
- ✅ `handle_successful_payment_webhook()`: 결제 성공 웹훅
- ✅ `handle_failed_payment_webhook()`: 결제 실패 웹훅

### 헬퍼 함수들
- ✅ `get_payment_by_id()`: 결제 정보 조회
- ✅ `get_subscription_by_schedule_id()`: 스케줄로 구독 조회
- ✅ `ensure_default_plan_exists()`: 기본 플랜 확인/생성

## ⚙️ 고급 테스트 옵션

### 커버리지 리포트 생성
```bash
# HTML 커버리지 리포트
pytest test_database.py --cov=database --cov-report=html
open htmlcov/index.html

# 터미널 커버리지 리포트
pytest test_database.py --cov=database --cov-report=term-missing
```

### 특정 조건별 테스트
```bash
# 실패 테스트만 재실행
pytest test_database.py --lf

# 느린 테스트 제외
pytest test_database.py -m "not slow"

# 특정 키워드 포함 테스트만 실행
pytest test_database.py -k "trial"
```

### 병렬 테스트 실행
```bash
# pytest-xdist 설치 후
pip install pytest-xdist
pytest test_database.py -n auto
```

## 🐛 디버깅 도구

### 1. 상세한 로그 출력
```bash
# 모든 print 문 출력
pytest test_database.py -s

# 실패한 테스트의 상세 정보
pytest test_database.py --tb=long
```

### 2. 특정 테스트만 디버깅
```bash
# 특정 테스트 함수만 실행
pytest test_database.py::TestTrialHistory::test_check_user_trial_history_new_user -s
```

### 3. 수동 테스트로 디버깅
```bash
# 대화형 수동 테스트
python manual_test_database.py --interactive

# 특정 기능만 테스트 (코드 수정 후)
python -c "
from manual_test_database import test_trial_history
test_trial_history()
"
```

## 📝 테스트 작성 가이드

### 새 테스트 추가하기

1. **단위 테스트 추가** (`test_database.py`):
```python
def test_new_function(self, mock_supabase):
    # Given
    mock_supabase.table.return_value.select.return_value.execute.return_value.data = [...]
    
    # When
    result = new_function(test_params)
    
    # Then
    assert result == expected_result
```

2. **수동 테스트 추가** (`manual_test_database.py`):
```python
def test_new_feature():
    print_separator("새 기능 테스트")
    try:
        # 실제 테스트 로직
        result = new_function(test_params)
        print(f"결과: {result}")
    except Exception as e:
        print(f"오류: {e}")
```

## 🔒 테스트 데이터 보안

### 테스트 환경 분리
- 프로덕션 DB와 별도의 테스트 DB 사용 권장
- 테스트용 Supabase 프로젝트 생성

### 테스트 데이터 정리
```python
# 테스트 후 데이터 정리 (수동 테스트 시 주의)
def cleanup_test_data(user_id):
    # 테스트 데이터 삭제 로직
    pass
```

## 📈 CI/CD 통합

### GitHub Actions 예시
```yaml
- name: Run Tests
  run: |
    pytest test_database.py -m "not integration" --cov=database
    
- name: Run Integration Tests
  env:
    SUPABASE_URL: ${{ secrets.TEST_SUPABASE_URL }}
    SUPABASE_ANON_KEY: ${{ secrets.TEST_SUPABASE_KEY }}
    RUN_INTEGRATION_TESTS: 1
  run: |
    pytest test_database.py::TestIntegration
```

## 🆘 문제 해결

### 자주 발생하는 문제들

1. **"ModuleNotFoundError: No module named 'database'"**
   ```bash
   # PYTHONPATH 설정 또는 현재 디렉토리에서 실행
   python -m pytest test_database.py
   ```

2. **"supabase connection failed"**
   ```bash
   # .env 파일 확인
   cat .env
   ```

3. **"IntegrationTest failed"**
   ```bash
   # 환경변수 설정 확인
   export RUN_INTEGRATION_TESTS=1
   ```

### 도움이 필요한 경우
- 테스트 로그 확인: `pytest test_database.py -v -s`
- 수동 테스트로 확인: `python manual_test_database.py --interactive`
- 개별 함수 테스트: Python REPL에서 직접 함수 호출

---

💡 **팁**: 개발 중에는 단위 테스트를 자주 실행하고, 배포 전에는 통합 테스트와 수동 테스트를 통해 전체 플로우를 확인하세요! 