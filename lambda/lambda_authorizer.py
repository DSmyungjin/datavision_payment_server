"""
Lambda Authorizer for API Gateway
Validates JWT tokens and checks user entitlements via Supabase REST API
"""
import json
import jwt
import os
import urllib3
from datetime import datetime, timezone
from typing import Dict
import dotenv

dotenv.load_dotenv()

# 환경 변수
SUPABASE_URL = os.environ.get('SUPABASE_URL')
SUPABASE_JWT_SECRET = os.environ.get('SUPABASE_JWT_SECRET')
SUPABASE_ANON_KEY = os.environ.get('SUPABASE_ANON_KEY')

# HTTP 클라이언트 (Lambda에서는 requests 대신 urllib3 사용 권장)
http = urllib3.PoolManager()

def lambda_handler(event, context=None):
    """Lambda Authorizer using direct Supabase REST API calls"""
    token = event.get('authorizationToken', '')
    
    try:
        # 1. JWT 토큰 확인 - 없으면 anonymous로 통과
        if not token or not token.startswith('Bearer '):
            # JWT 없음 - anonymous 사용자로 처리
            print("No JWT token provided - allowing anonymous access")
            return {
                "principalId": "anonymous",
                "policyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [{
                        "Action": "execute-api:Invoke",
                        "Effect": "Allow",
                        "Resource": event['methodArn']
                    }]
                },
                "context": {
                    "userId": "anonymous",
                    "email": "",
                    "plan": "ANONYMOUS",
                    "planId": "0",
                    "permissions": "anonymous",
                    "expiresAt": "",
                    "hasActiveEntitlement": "false"
                }
            }
            
        jwt_token = token.split(' ')[1]
        
        # JWT 디코드 및 검증
        decoded = jwt.decode(
            jwt_token, 
            SUPABASE_JWT_SECRET, 
            algorithms=["HS256"],
            options={"verify_aud": False}
        )
        
        user_id = decoded.get('sub')
        if not user_id:
            raise Exception('Invalid token - no user ID')
        
        # 2. Supabase REST API로 entitlement 확인 (JWT 토큰 사용)
        # 현재 시간보다 expires_at이 큰 활성 entitlement 조회
        current_time = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        
        # Supabase REST API 호출
        url = f"{SUPABASE_URL}/rest/v1/user_entitlements"
        params = {
            'user_id': f'eq.{user_id}',
            'expires_at': f'gt.{current_time}',
            'select': 'id,plan_id,expires_at,metadata,plans(id,name,price)',
            'order': 'expires_at.desc',
            'limit': '1'
        }
        
        # 쿼리 스트링 생성
        query_string = '&'.join([f"{k}={v}" for k, v in params.items()])
        full_url = f"{url}?{query_string}"
        
        # API 호출 (사용자의 JWT 토큰 사용)
        response = http.request(
            'GET',
            full_url,
            headers={
                'Authorization': f'Bearer {jwt_token}',  # 사용자 JWT 토큰 사용
                'apikey': SUPABASE_ANON_KEY,  # Supabase anon key (필수)
                'Content-Type': 'application/json'
            }
        )
        
        if response.status != 200:
            print(f"Supabase API error: {response.status} - {response.data}")
            raise Exception('Failed to check entitlement')
        
        entitlements = json.loads(response.data.decode('utf-8'))
        
        # 3. 권한 확인
        if not entitlements:
            # Entitlement가 없으면 권한 없음으로 처리 (모든 사용자는 최소 FREE 플랜을 가져야 함)
            print(f"No active entitlement found for user {user_id}")
            raise Exception('No active subscription or entitlement')
        else:
            entitlement = entitlements[0]
            plan_info = entitlement.get('plans', {})
            plan_name = plan_info.get('name', 'FREE')
            plan_id = plan_info.get('id', 0)
            expires_at = entitlement.get('expires_at')
        
        # 4. 플랜별 권한 매핑
        plan_permissions = {
            'FREE': ['free'],
            'BASIC': ['free', 'basic'],
            'PREMIUM': ['free', 'basic', 'premium'],
            'ENTERPRISE': ['free', 'basic', 'premium', 'enterprise']
        }
        
        permissions = plan_permissions.get(plan_name, ['free'])
        
        # 5. IAM Policy 생성
        policy = {
            "principalId": user_id,
            "policyDocument": {
                "Version": "2012-10-17",
                "Statement": [{
                    "Action": "execute-api:Invoke",
                    "Effect": "Allow",
                    "Resource": event['methodArn']
                }]
            },
            "context": {
                "userId": user_id,
                "email": decoded.get('email'),
                "plan": plan_name,
                "planId": str(plan_id),
                "permissions": ','.join(permissions),
                "expiresAt": expires_at or "",
                "hasActiveEntitlement": "true" if entitlements else "false"
            }
        }
        
        print(f"Authorization successful for user {user_id} with plan {plan_name}")
        return policy
        
    except jwt.ExpiredSignatureError:
        print("JWT token expired")
        raise Exception('Unauthorized')
    except jwt.InvalidTokenError as e:
        print(f"JWT validation error: {e}")
        raise Exception('Unauthorized')
    except Exception as e:
        print(f"Authorization failed: {e}")
        raise Exception('Unauthorized')


# def generate_deny_policy(principal_id: str, resource: str) -> Dict:
#     """거부 정책 생성"""
#     return {
#         "principalId": principal_id,
#         "policyDocument": {
#             "Version": "2012-10-17",
#             "Statement": [{
#                 "Action": "execute-api:Invoke",
#                 "Effect": "Deny",
#                 "Resource": resource
#             }]
#         }
#     }


# 로컬 테스트용
if __name__ == "__main__":
    # 테스트 이벤트
    test_event = {
        "type": "REQUEST",
        "authorizationToken": "Bearer eyJhbGciOiJIUzI1NiIsImtpZCI6IkhoZ2FLZFdQRnBWblA3d3UiLCJ0eXAiOiJKV1QifQ.eyJpc3MiOiJodHRwczovL2Z4aXN4emFqa2R6eGh6cXVrd3hzLnN1cGFiYXNlLmNvL2F1dGgvdjEiLCJzdWIiOiIxMjIxZTUxOS0zMzc2LTRjNGEtYmI4ZC1hZTNiOTBmZDNhYzEiLCJhdWQiOiJhdXRoZW50aWNhdGVkIiwiZXhwIjoxNzUyMTg5MjQ4LCJpYXQiOjE3NTIxODU2NDgsImVtYWlsIjoidGVzdEBkYXRhLXZpc2lvbi5uZXQiLCJwaG9uZSI6IiIsImFwcF9tZXRhZGF0YSI6eyJwcm92aWRlciI6ImVtYWlsIiwicHJvdmlkZXJzIjpbImVtYWlsIl19LCJ1c2VyX21ldGFkYXRhIjp7ImVtYWlsX3ZlcmlmaWVkIjp0cnVlfSwicm9sZSI6ImF1dGhlbnRpY2F0ZWQiLCJhYWwiOiJhYWwxIiwiYW1yIjpbeyJtZXRob2QiOiJwYXNzd29yZCIsInRpbWVzdGFtcCI6MTc1MjA0ODg5Mn1dLCJzZXNzaW9uX2lkIjoiNjc5MzExZmQtNzg3OS00ODE2LWE3OGYtMjE4ZjNjNDllMTQyIiwiaXNfYW5vbnltb3VzIjpmYWxzZX0.dfr9J6UbJfjUJDOvrJ2cAhODzLvRy2u6SVov71-_nxM",
        "methodArn": "arn:aws:execute-api:us-east-1:123456789012:abcdef123/prod/GET/user/profile"
    }
    
    # 환경 변수 설정 (테스트용)
    # os.environ['SUPABASE_URL'] = 'https://your-project.supabase.co'
    # os.environ['SUPABASE_JWT_SECRET'] = 'your-jwt-secret'
    
    try:
        result = lambda_handler(test_event, None)
        print(json.dumps(result, indent=2))
    except Exception as e:
        print(f"Error: {e}")