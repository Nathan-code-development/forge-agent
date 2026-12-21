import re, sys
from pathlib import Path
files = ["backend/src/main/resources/application.yml", "deploy/nginx-tuji.conf", "deploy/tuji.sh",
         "deploy/tuji.env.example", "frontend/vite.config.js"]
errs = []
for f in files:
    t = Path(f).read_text(encoding="utf-8")
    if "8080" in t: errs.append(f"{f} 仍含 8080")
    if "8090" not in t: errs.append(f"{f} 没有 8090")
ch = Path("docs/CHANGELOG.md").read_text(encoding="utf-8")
if "Backend moved from 8000 to 8080" not in ch: errs.append("改了 CHANGELOG 历史条目")
y = Path(files[0]).read_text(encoding="utf-8")
if "3306" not in y or "6379" not in y: errs.append("动了 MySQL/Redis 端口")
if "5173" not in Path(files[4]).read_text(encoding="utf-8"): errs.append("动了前端 dev 端口")
if "listen 3004" not in Path(files[1]).read_text(encoding="utf-8"): errs.append("动了 nginx 监听端口")
print("\n".join(errs) or "OK"); sys.exit(1 if errs else 0)
