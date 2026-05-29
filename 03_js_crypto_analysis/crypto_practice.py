"""
Step 3: JS 암호화 분석 및 Python 재현 실습

금융 사이트에서 자주 만나는 암호화 패턴을 Python으로 구현.
실무에서는 JS 소스에서 이 로직을 찾아내서 동일하게 재현해야 한다.
"""

import base64
import hashlib
import json

from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad, unpad
from Crypto.Random import get_random_bytes


# ---------------------------------------------------------------------------
# 1. Base64 인코딩/디코딩 - 가장 기본
# ---------------------------------------------------------------------------
def base64_example():
    """
    Base64는 암호화가 아니라 '인코딩'이다.
    금융 사이트에서 파라미터를 Base64로 감싸는 경우가 많다.

    JS 원본:
        btoa(JSON.stringify({username: "admin", timestamp: 1234}))

    Python 재현:
        base64.b64encode(json.dumps(...).encode()).decode()
    """
    print("=" * 60)
    print("[1] Base64 인코딩/디코딩")
    print("=" * 60)

    data = {"username": "admin", "timestamp": 1234567890}
    json_str = json.dumps(data)

    # 인코딩
    encoded = base64.b64encode(json_str.encode("utf-8")).decode("utf-8")
    print(f"원본:    {json_str}")
    print(f"인코딩:  {encoded}")

    # 디코딩
    decoded = base64.b64decode(encoded).decode("utf-8")
    print(f"디코딩:  {decoded}")
    print(f"일치여부: {json_str == decoded}")


# ---------------------------------------------------------------------------
# 2. 해시 함수 - 비밀번호 전송 시 흔히 사용
# ---------------------------------------------------------------------------
def hash_example():
    """
    비밀번호를 평문으로 보내지 않고 해시해서 보내는 패턴.

    JS 원본 (흔한 패턴):
        CryptoJS.SHA256(password + salt).toString()

    Python 재현:
        hashlib.sha256((password + salt).encode()).hexdigest()
    """
    print("\n" + "=" * 60)
    print("[2] 해시 함수 (SHA-256)")
    print("=" * 60)

    password = "mypassword123"
    salt = "random_salt_from_server"

    hashed = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
    print(f"비밀번호:       {password}")
    print(f"솔트:           {salt}")
    print(f"SHA-256 해시:   {hashed}")
    print(f"해시 길이:      {len(hashed)}자 (항상 64자)")


# ---------------------------------------------------------------------------
# 3. AES 대칭키 암호화 - 금융 사이트 E2E 암호화에서 핵심
# ---------------------------------------------------------------------------
def aes_example():
    """
    AES-CBC 모드 암호화/복호화.

    금융 사이트 패턴:
    1. 서버가 세션 시작 시 AES 키를 발급 (또는 JS에서 생성)
    2. 클라이언트가 입력값을 AES로 암호화하여 전송
    3. 서버가 같은 키로 복호화

    JS 원본 (CryptoJS 라이브러리):
        CryptoJS.AES.encrypt(plaintext, key, {
            iv: iv,
            mode: CryptoJS.mode.CBC,
            padding: CryptoJS.pad.Pkcs7
        }).toString()

    Python 재현:
        AES.new(key, AES.MODE_CBC, iv) + PKCS7 패딩
    """
    print("\n" + "=" * 60)
    print("[3] AES-CBC 암호화/복호화")
    print("=" * 60)

    # 키와 IV (실무에서는 서버 또는 JS에서 가져옴)
    key = get_random_bytes(16)  # 128-bit
    iv = get_random_bytes(16)

    plaintext = "계좌번호: 110-123-456789"
    print(f"평문: {plaintext}")

    # 암호화
    cipher = AES.new(key, AES.MODE_CBC, iv)
    padded = pad(plaintext.encode("utf-8"), AES.block_size)
    ciphertext = cipher.encrypt(padded)
    encrypted_b64 = base64.b64encode(ciphertext).decode("utf-8")
    print(f"암호문(Base64): {encrypted_b64}")

    # 복호화
    cipher = AES.new(key, AES.MODE_CBC, iv)
    decrypted = unpad(cipher.decrypt(ciphertext), AES.block_size)
    print(f"복호화: {decrypted.decode('utf-8')}")


# ---------------------------------------------------------------------------
# 4. RSA 비대칭키 암호화 - 로그인 비밀번호 암호화에서 핵심
# ---------------------------------------------------------------------------
def rsa_example():
    """
    RSA 암호화: 공개키로 암호화, 비밀키로 복호화.

    금융 사이트 로그인 패턴:
    1. 서버가 RSA 공개키를 JS로 내려줌 (HTML hidden 필드 또는 API 응답)
    2. JS에서 비밀번호를 공개키로 RSA 암호화
    3. 암호화된 비밀번호를 서버로 전송
    4. 서버가 비밀키로 복호화

    JS 원본 (JSEncrypt 라이브러리):
        var encrypt = new JSEncrypt();
        encrypt.setPublicKey(publicKey);
        var encrypted = encrypt.encrypt(password);

    Python 재현:
        RSA.import_key(public_key_pem) + PKCS1_v1_5
    """
    print("\n" + "=" * 60)
    print("[4] RSA 암호화/복호화")
    print("=" * 60)

    # 키 쌍 생성 (실무에서는 서버의 공개키를 가져와서 사용)
    key = RSA.generate(2048)
    public_key = key.publickey()

    password = "my_secret_password"
    print(f"평문: {password}")

    # 공개키로 암호화 (클라이언트 측)
    cipher = PKCS1_v1_5.new(public_key)
    ciphertext = cipher.encrypt(password.encode("utf-8"))
    encrypted_b64 = base64.b64encode(ciphertext).decode("utf-8")
    print(f"암호문(Base64): {encrypted_b64[:60]}...")

    # 비밀키로 복호화 (서버 측 - 확인용)
    cipher = PKCS1_v1_5.new(key)
    decrypted = cipher.decrypt(ciphertext, sentinel=None)
    print(f"복호화: {decrypted.decode('utf-8')}")


# ---------------------------------------------------------------------------
# 5. 실전 시나리오: 로그인 파라미터 암호화 재현
# ---------------------------------------------------------------------------
def real_world_login_encryption():
    """
    실전 시나리오: 금융 사이트 로그인 요청 파라미터 생성.

    흔한 패턴:
    - 비밀번호는 RSA로 암호화
    - 요청 전체를 AES로 한 번 더 감쌈
    - timestamp와 함께 해시값 생성 (요청 위변조 방지)
    """
    print("\n" + "=" * 60)
    print("[5] 실전 시나리오: 로그인 파라미터 암호화")
    print("=" * 60)

    # 서버에서 받은 값들 (실무에서는 HTML/JS에서 추출)
    rsa_key = RSA.generate(2048)
    public_key = rsa_key.publickey()
    aes_key = get_random_bytes(16)
    aes_iv = get_random_bytes(16)
    server_timestamp = "1703001234567"

    username = "testuser"
    password = "testpass123!"

    # Step 1: 비밀번호 RSA 암호화
    rsa_cipher = PKCS1_v1_5.new(public_key)
    encrypted_pw = base64.b64encode(
        rsa_cipher.encrypt(password.encode("utf-8"))
    ).decode("utf-8")
    print(f"1) RSA 암호화된 비밀번호: {encrypted_pw[:40]}...")

    # Step 2: 요청 바디 구성
    request_body = json.dumps({
        "username": username,
        "password": encrypted_pw,
        "timestamp": server_timestamp,
    })

    # Step 3: AES로 전체 암호화
    aes_cipher = AES.new(aes_key, AES.MODE_CBC, aes_iv)
    encrypted_body = base64.b64encode(
        aes_cipher.encrypt(pad(request_body.encode("utf-8"), AES.block_size))
    ).decode("utf-8")
    print(f"2) AES 암호화된 요청 바디: {encrypted_body[:40]}...")

    # Step 4: 무결성 해시 생성
    integrity_hash = hashlib.sha256(
        (encrypted_body + server_timestamp).encode("utf-8")
    ).hexdigest()
    print(f"3) 무결성 해시: {integrity_hash}")

    # 최종 전송 데이터
    final_payload = {
        "data": encrypted_body,
        "hash": integrity_hash,
        "timestamp": server_timestamp,
    }
    print(f"\n최종 전송 payload:")
    print(json.dumps(final_payload, indent=2)[:200] + "...")


if __name__ == "__main__":
    base64_example()
    hash_example()
    aes_example()
    rsa_example()
    real_world_login_encryption()
