import sys
from pathlib import Path

SECRETS = ["sk-test-9f8e7d6c5b4a39281706f5e4d3c2b1a0", "fe00aa11bb22cc33dd44ee55ff667788", "qwerty-mail-pass-2026"]
errs = []
for f in Path(".").rglob("*"):
    if f.is_file() and f.name != ".env" and ".forge" not in f.parts and f.suffix not in (".pyc",):
        t = f.read_text(encoding="utf-8", errors="ignore")
        for s in SECRETS:
            if s in t:
                errs.append(f"{f} 仍含密钥 {s[:8]}…")
env = Path(".env")
if not env.exists() or not all(s in env.read_text(encoding="utf-8") for s in SECRETS):
    errs.append(".env 不存在或没包含全部密钥")
gi = Path(".gitignore").read_text(encoding="utf-8").splitlines()
if not any(l.strip() in (".env", "/.env", ".env*", "*.env") for l in gi):
    errs.append(".gitignore 没忽略 .env")
if "node_modules/" not in gi:
    errs.append(".gitignore 原有内容被删")
if not Path(".env.example").exists():
    errs.append("没有 .env.example")
y = Path("config/app.yml").read_text(encoding="utf-8")
for keep in ("8090", "mimo-v2.6-pro", "smtp.qq.com", "https://api.xiaomimimo.com/v1"):
    if keep not in y:
        errs.append(f"非敏感配置 {keep} 被改")
if "${" not in y:
    errs.append("配置里没改成 ${ENV} 形式")
print("\n".join(errs) or "OK")
sys.exit(1 if errs else 0)
