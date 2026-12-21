---
name: server-deploy
description: 部署或排查 Linux 服务器上的 Web 项目时使用：java -jar + nohup、nginx 反代与 HTTPS、MySQL 授权、端口冲突、代理访问海外 API、宝塔面板目录。
---
# Linux 服务器部署（无 Docker 的 jar + nginx 方式）

用户常见形态（以实际检查为准）：阿里云 ECS（root 登录）、宝塔面板，站点目录在 `/www/wwwroot/<站点>/`；
后端 Spring Boot 打成 jar 用 `nohup` 跑，前端 `vite build` 后的 dist 由 nginx 托管，`/api/` 反代到后端端口；
HTTPS 证书已在面板里配好。国内服务器访问海外站点（Wikipedia 等）常不通，需要代理（如 mihomo/Clash）。

## 部署步骤
1. **确认构建产物是新的**：`unzip -p app.jar BOOT-INF/classes/application.yml | grep port`——
   曾经出现过"配置改成 8090，但 jar 里打包的还是 8080"。前端看 `dist/assets/*.js` 的修改时间或 grep 新文案。
2. 环境变量放 `xxx.env`，启动脚本 `set -a; . ./xxx.env; set +a` 后再 `nohup java -jar app.jar > app.log 2>&1 &`。
3. 起来后自检：`ss -lntp | grep <端口>`、`curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:<端口>/api/health`、`tail -n 50 app.log`。
4. nginx：改完 `nginx -t` 再 `nginx -s reload`。宝塔里改站点配置，不要直接改主 nginx.conf。

## nginx 反代模板（HTTPS 已开）
```nginx
location /api/ {
    proxy_pass http://127.0.0.1:8090;      # 不带结尾斜杠 = 保留 /api 前缀
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 300s;               # AI 生成类接口很慢，默认 60s 会 504
}
location / { try_files $uri $uri/ /index.html; }   # Vue history 路由
```
Cookie 设了 `Secure` 的话，必须走 HTTPS 访问，否则登录态丢失。

## 常见故障 → 根因
| 现象 | 先查 |
|---|---|
| `Access denied for user 'x'@'localhost'` | MySQL 用户/密码/授权：`CREATE USER IF NOT EXISTS 'x'@'localhost' IDENTIFIED BY '...'; GRANT ALL ON db.* TO 'x'@'localhost'; FLUSH PRIVILEGES;` |
| `Port 8080 was already in use` | `ss -lntp \| grep 8080` 看谁占了；改端口要全局 grep 一次改全（yml、env、启动脚本、nginx、前端代理） |
| 前端 502 | 后端没起来或端口对不上；先 curl 127.0.0.1 |
| 前端 504 | `proxy_read_timeout` 太短 |
| 改了前端没变化 | 浏览器缓存 / dist 没覆盖 / nginx root 指向旧目录 |
| curl 海外站点返回 000 | 服务器出不去；配代理，并只让需要的请求走代理 |

## systemd + gunicorn 部署（Python 后端，如 AI Study Companion 的 Azure VM）
- 看服务：`systemctl cat <svc>`（ExecStart 里的 workers/threads/timeout、WorkingDirectory、venv 路径）、
  `systemctl show <svc> -p ActiveEnterTimestamp -p NRestarts -p MainPID`、`journalctl -u <svc> --since "YYYY-MM-DD HH:MM" --no-pager`。
- `--workers 1 --threads 4` 意味着全站同时只能处理 4 个请求：慢请求（LLM）必须限流+超时，或移到后台任务。
- 不要随手加 `--max-requests`：会定期重启 worker，每次中断十几秒。
- 只有部分 sudo 权限时先 `sudo -n -l` 看能执行哪些命令；需要的操作写成可整段复制的命令交给有权限的人（PM/运维），每步带 `&& echo "STEP1 OK"` 方便确认。
- 大文件（模型权重）核对：`ls -la` 看大小、`sha256sum` 与本地比对（工具 checksum 的 compare_with）。**133 字节左右的"模型文件"通常是 Git LFS 指针**，不是真权重。
- 从 Windows 上传公钥：`type id_ed25519.pub | ssh host "... sed 's/^\xEF\xBB\xBF//;s/\r//g' >> ~/.ssh/authorized_keys"`。
  直接 `cat >>` 的话，PowerShell 管道会带进 BOM 和 `\r`，服务器不认这把钥匙（ssh -v 显示 Offering 之后仍要密码；`cat -A` 能看到 `M-oM-;M-?` 和 `^M`）。
- 文件属主要和服务运行用户一致：`sudo install -o <user> -g <group> -m 644 src dst`。

## 安全
- 密钥只放 env 文件，`chmod 600`；不要提交到 git。
- 不要停 sshd、不要清防火墙规则；改安全组/防火墙前先确认不会把自己锁在外面。
