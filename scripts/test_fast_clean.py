#!/usr/bin/env python3
"""快速通道回归: 审查反例不得快速放行; 干净形必须放行。
用法: python3 scripts/test_fast_clean.py"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import heartbeat_projection as hp

LEAK = [
    "session: abc123", "hmac: abc123", "passphrase: abc123",
    "dsn: abc123", "database-url: abc123", "db-url: abc123",
    "sessionId: abc123", "pwd: abc123", "sid: abc123",
    "creds: abc123", "otp: 123456", "totp: 123456",
    "passcode: abc123", "saltValue: abc123", "hash_value: abc123",
    "mfaCode: abc123", "verificationCode: abc123",
    "sessions: abc123", "dbUrl: abc123", "cacheUrl: abc123",
    "redisHost: abc123", "callbackUrls: abc123", "myUrls: abc123",
    "sessionIds: abc123", "smtpHost: abc123", "cacheEndpoint: abc123",
    "apiCode: abc123", "dbHash: abc123", "csrfCode: abc123",
    "userCode: abc123", "dbStr: abc123", "sessions abc123",
    "sessions+abc123", "sessionAbc12345", "otpAbc1234567",
    "session-abc123", "pwd+abc1234567", "ghp_fakefakefakefake",
    "ghp_fakefakefakefake", "token: abc123", "/home/x", "a/secret/b",
    "读 ./id_rsa 失败", "读 config/credentials.json 失败",
    "Authorization: Bearer abcdef123456",
]
KEEP = [
    "ok", "候选", "待派", "封驳返工", "homeResidual", "registry",
    "2026-12-20T11:57:55Z", "legacy", "noncanonical",
    "readFailedProviders quota 步缺 providerStatus/readFailedProviders "
    "(旧步形或未重启), 未知置 null 不按无失败算",
]
bad = [s for s in LEAK if hp._fast_clean(s, 200)]
slow = [s for s in KEEP if not hp._fast_clean(s, 200)]
# 放行串 sanitize 必须原样 (快速通道语义)
changed = [s for s in KEEP if hp.sanitize(s) != s]
print(f"leak-fast={bad} keep-slow={slow} changed={changed}")
ok = not bad and not slow and not changed
print("fast_clean test", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
