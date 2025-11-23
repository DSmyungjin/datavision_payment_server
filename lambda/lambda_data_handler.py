"""
Data Lambda Handler
Handles data requests after authorization
"""
import json
import os
import pymysql
from decimal import Decimal
from datetime import datetime, date

# RDS 연결 정보
DB_HOST = os.environ.get('DB_HOST')
DB_USER = os.environ.get('DB_USER')
DB_PASSWORD = os.environ.get('DB_PASSWORD')
DB_NAME = os.environ.get('DB_NAME')


class DecimalEncoder(json.JSONEncoder):
    """Decimal 타입을 JSON으로 변환하기 위한 인코더"""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        return super().default(obj)


def get_db_connection():
    """RDS 연결 생성"""
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        cursorclass=pymysql.cursors.DictCursor,
        charset='utf8mb4'
    )


def lambda_handler(event, context):
    """Data access handler - authorization already done by authorizer"""
    try:
        # Authorizer에서 전달된 context 정보
        auth_context = event['requestContext']['authorizer']
        user_id = auth_context['userId']
        plan = auth_context['plan']
        permissions = auth_context['permissions'].split(',')
        
        # HTTP 메서드와 경로
        http_method = event['httpMethod']
        path = event['path']
        path_params = event.get('pathParameters', {})
        query_params = event.get('queryStringParameters', {})
        
        print(f"Request: {http_method} {path} by user {user_id} (plan: {plan})")
        
        # 라우팅
        if path == '/api/user/profile' and http_method == 'GET':
            # Anonymous 사용자는 프로필 접근 불가
            if user_id == 'anonymous':
                return {
                    'statusCode': 401,
                    'body': json.dumps({'error': 'Authentication required'})
                }
            return get_user_profile(user_id)
            
        elif path == '/api/user/data' and http_method == 'GET':
            return get_user_data(user_id, query_params)
            
        elif path.startswith('/api/analytics') and http_method == 'GET':
            # Analytics는 PREMIUM 이상만 접근 가능 (premium 권한 필요)
            if 'premium' not in permissions:
                return {
                    'statusCode': 403,
                    'body': json.dumps({
                        'error': 'Premium subscription required',
                        'current_plan': plan
                    })
                }
            return get_analytics_data(user_id, query_params)
            
        elif path.startswith('/api/export') and http_method == 'POST':
            # Export는 BASIC 이상만 접근 가능 (basic 권한 필요)
            if 'basic' not in permissions:
                return {
                    'statusCode': 403,
                    'body': json.dumps({
                        'error': 'Basic subscription or higher required',
                        'current_plan': plan
                    })
                }
            return create_export_job(user_id, json.loads(event.get('body', '{}')))
            
        # 공개 API - 인증 없이 접근 가능
        elif path == '/api/public/plans' and http_method == 'GET':
            return get_public_plans()
            
        elif path == '/api/public/health' and http_method == 'GET':
            return {
                'statusCode': 200,
                'body': json.dumps({
                    'status': 'healthy',
                    'timestamp': datetime.now().isoformat()
                })
            }
            
        else:
            return {
                'statusCode': 404,
                'body': json.dumps({'error': 'Not found'})
            }
            
    except Exception as e:
        print(f"Error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Internal server error'})
        }


def get_user_profile(user_id: str):
    """사용자 프로필 조회"""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            sql = """
                SELECT 
                    u.id,
                    u.email,
                    u.nickname,
                    u.created_at,
                    COUNT(DISTINCT o.id) as total_orders,
                    COALESCE(SUM(o.amount), 0) as total_spent
                FROM users u
                LEFT JOIN orders o ON u.id = o.user_id
                WHERE u.id = %s
                GROUP BY u.id
            """
            cursor.execute(sql, (user_id,))
            profile = cursor.fetchone()
            
            if not profile:
                return {
                    'statusCode': 404,
                    'body': json.dumps({'error': 'User not found'})
                }
            
            return {
                'statusCode': 200,
                'headers': {
                    'Content-Type': 'application/json'
                },
                'body': json.dumps(profile, cls=DecimalEncoder)
            }
            
    finally:
        connection.close()


def get_user_data(user_id: str, params: dict):
    """사용자 데이터 조회"""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            # 페이지네이션
            page = int(params.get('page', 1))
            limit = min(int(params.get('limit', 20)), 100)  # 최대 100개
            offset = (page - 1) * limit
            
            # 데이터 조회
            sql = """
                SELECT 
                    d.*,
                    c.name as category_name
                FROM user_data d
                LEFT JOIN categories c ON d.category_id = c.id
                WHERE d.user_id = %s
                ORDER BY d.created_at DESC
                LIMIT %s OFFSET %s
            """
            cursor.execute(sql, (user_id, limit, offset))
            data = cursor.fetchall()
            
            # 전체 카운트
            count_sql = "SELECT COUNT(*) as total FROM user_data WHERE user_id = %s"
            cursor.execute(count_sql, (user_id,))
            total = cursor.fetchone()['total']
            
            return {
                'statusCode': 200,
                'headers': {
                    'Content-Type': 'application/json'
                },
                'body': json.dumps({
                    'data': data,
                    'pagination': {
                        'page': page,
                        'limit': limit,
                        'total': total,
                        'total_pages': (total + limit - 1) // limit
                    }
                }, cls=DecimalEncoder)
            }
            
    finally:
        connection.close()


def get_analytics_data(user_id: str, params: dict):
    """분석 데이터 조회 (Premium 기능)"""
    connection = get_db_connection()
    try:
        with connection.cursor() as cursor:
            # 기간 파라미터
            start_date = params.get('start_date', '2024-01-01')
            end_date = params.get('end_date', datetime.now().strftime('%Y-%m-%d'))
            
            # 일별 통계
            sql = """
                SELECT 
                    DATE(created_at) as date,
                    COUNT(*) as count,
                    SUM(amount) as total_amount,
                    AVG(amount) as avg_amount
                FROM user_transactions
                WHERE user_id = %s
                    AND DATE(created_at) BETWEEN %s AND %s
                GROUP BY DATE(created_at)
                ORDER BY date DESC
            """
            cursor.execute(sql, (user_id, start_date, end_date))
            daily_stats = cursor.fetchall()
            
            # 카테고리별 통계
            category_sql = """
                SELECT 
                    c.name as category,
                    COUNT(*) as count,
                    SUM(t.amount) as total
                FROM user_transactions t
                JOIN categories c ON t.category_id = c.id
                WHERE t.user_id = %s
                    AND DATE(t.created_at) BETWEEN %s AND %s
                GROUP BY c.id, c.name
                ORDER BY total DESC
            """
            cursor.execute(category_sql, (user_id, start_date, end_date))
            category_stats = cursor.fetchall()
            
            return {
                'statusCode': 200,
                'headers': {
                    'Content-Type': 'application/json'
                },
                'body': json.dumps({
                    'period': {
                        'start': start_date,
                        'end': end_date
                    },
                    'daily_stats': daily_stats,
                    'category_stats': category_stats
                }, cls=DecimalEncoder)
            }
            
    finally:
        connection.close()


def create_export_job(user_id: str, body: dict):
    """데이터 내보내기 작업 생성"""
    export_type = body.get('type', 'csv')
    date_range = body.get('date_range', {})
    
    # 여기서는 실제로 SQS나 Step Functions로 비동기 작업을 트리거
    # 예시로 간단한 응답만 반환
    job_id = f"export_{user_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    
    return {
        'statusCode': 202,  # Accepted
        'headers': {
            'Content-Type': 'application/json'
        },
        'body': json.dumps({
            'job_id': job_id,
            'status': 'queued',
            'message': 'Export job created. You will receive an email when ready.'
        })
    }


def get_public_plans():
    """공개 플랜 목록 조회 (인증 불필요)"""
    try:
        # 실제로는 Supabase나 RDS에서 조회
        plans = [
            {
                'id': 1,
                'name': 'FREE',
                'price': 0,
                'features': ['Basic features', '10 API calls/day']
            },
            {
                'id': 2,
                'name': 'BASIC',
                'price': 9900,
                'features': ['All FREE features', 'Export data', '1000 API calls/day']
            },
            {
                'id': 3,
                'name': 'PREMIUM',
                'price': 29900,
                'features': ['All BASIC features', 'Analytics', 'Unlimited API calls']
            }
        ]
        
        return {
            'statusCode': 200,
            'headers': {
                'Content-Type': 'application/json'
            },
            'body': json.dumps({'plans': plans})
        }
    except Exception as e:
        return {
            'statusCode': 500,
            'body': json.dumps({'error': 'Failed to fetch plans'})
        }


# 로컬 테스트용
if __name__ == "__main__":
    test_event = {
        "httpMethod": "GET",
        "path": "/api/user/profile",
        "requestContext": {
            "authorizer": {
                "userId": "123e4567-e89b-12d3-a456-426614174000",
                "email": "test@example.com",
                "plan": "PREMIUM",
                "permissions": "basic_read,basic_write,export,analytics,api_access"
            }
        }
    }
    
    # 환경 변수 설정 (테스트용)
    os.environ['DB_HOST'] = 'localhost'
    os.environ['DB_USER'] = 'root'
    os.environ['DB_PASSWORD'] = 'password'
    os.environ['DB_NAME'] = 'test_db'
    
    result = lambda_handler(test_event, None)
    print(json.dumps(result, indent=2))