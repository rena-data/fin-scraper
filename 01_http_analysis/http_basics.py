"""
Step 1: HTTP 통신 기초 분석
- requests 라이브러리로 HTTP 요청/응답 구조 이해
- 헤더, 쿠키, 세션의 동작 원리 실습
"""

import requests


def analyze_request_response():
    """HTTP 요청/응답 구조를 직접 확인하는 실습."""

    # 1. 기본 GET 요청 - 응답 구조 분석
    print("=" * 60)
    print("[1] GET 요청 - 응답 구조 분석")
    print("=" * 60)

    resp = requests.get("https://httpbin.org/get", params={"key": "value"})

    print(f"Status Code: {resp.status_code}")
    print(f"Headers: {dict(resp.headers)}")
    print(f"Response Body:\n{resp.json()}")

    # 2. POST 요청 - Form Data vs JSON 차이
    print("\n" + "=" * 60)
    print("[2] POST 요청 - Form Data 전송")
    print("=" * 60)

    # Form Data (로그인에서 가장 흔한 방식)
    resp = requests.post(
        "https://httpbin.org/post",
        data={"username": "testuser", "password": "testpass"},
    )
    print(f"Content-Type 확인: {resp.json()['headers'].get('Content-Type')}")
    print(f"서버가 받은 Form Data: {resp.json()['form']}")

    # JSON (API 통신에서 흔한 방식)
    print("\n[2-1] POST 요청 - JSON 전송")
    resp = requests.post(
        "https://httpbin.org/post",
        json={"username": "testuser", "password": "testpass"},
    )
    print(f"Content-Type 확인: {resp.json()['headers'].get('Content-Type')}")
    print(f"서버가 받은 JSON: {resp.json()['json']}")

    # 3. 커스텀 헤더 - 실제 브라우저처럼 위장
    print("\n" + "=" * 60)
    print("[3] 커스텀 헤더 - 브라우저 위장")
    print("=" * 60)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
        "Referer": "https://example.com/login",
    }
    resp = requests.get("https://httpbin.org/headers", headers=headers)
    print(f"서버가 받은 헤더:\n{resp.json()['headers']}")


def session_cookie_practice():
    """세션과 쿠키 관리 실습 - 금융 스크래핑의 핵심."""

    print("\n" + "=" * 60)
    print("[4] 세션/쿠키 관리")
    print("=" * 60)

    # Session 객체: 쿠키를 자동으로 유지해줌
    session = requests.Session()

    # 첫 번째 요청: 서버가 쿠키를 설정
    session.get("https://httpbin.org/cookies/set/session_id/abc123")
    print(f"세션에 저장된 쿠키: {dict(session.cookies)}")

    # 두 번째 요청: 쿠키가 자동으로 포함됨
    resp = session.get("https://httpbin.org/cookies")
    print(f"서버가 확인한 쿠키: {resp.json()}")

    # 이것이 중요한 이유:
    # 금융 사이트 로그인 후 세션 쿠키가 유지되어야
    # 이후 잔액 조회, 거래내역 조회가 가능


def redirect_analysis():
    """리다이렉트 추적 - 로그인 후 흐름 분석에 필수."""

    print("\n" + "=" * 60)
    print("[5] 리다이렉트 추적")
    print("=" * 60)

    # allow_redirects=False로 리다이렉트를 수동 추적
    resp = requests.get(
        "https://httpbin.org/redirect/2",
        allow_redirects=False,
    )
    print(f"첫 응답 Status: {resp.status_code}")
    print(f"리다이렉트 위치: {resp.headers.get('Location')}")

    # 전체 리다이렉트 체인 확인
    resp = requests.get("https://httpbin.org/redirect/2")
    print(f"\n리다이렉트 체인:")
    for i, r in enumerate(resp.history):
        print(f"  {i+1}. {r.status_code} -> {r.headers.get('Location')}")
    print(f"  최종: {resp.status_code} {resp.url}")


if __name__ == "__main__":
    analyze_request_response()
    session_cookie_practice()
    redirect_analysis()
