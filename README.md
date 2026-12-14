# 《秋招10天》网页小游戏

网页端秋招模拟小游戏，含单页前端与零依赖 Python + SQLite 匿名玩家统计后台。

## 目录结构

- `index.html`：完整单页游戏前端（当前版本 `gameplay-rc3`，内嵌像素字体、音效与前端埋点队列）
- `analytics/server.py`：零第三方依赖的统计采集接口 + 管理后台（Python 3.10+ / SQLite WAL）
- `scripts/check_all.py`：静态规则检查与统计端到端自动化验证脚本

## 本地试玩与调试统计

在项目根目录运行（PowerShell）：

```powershell
$env:ANALYTICS_ADMIN_PASSWORD="your-local-password"
python analytics/server.py
```

- 试玩入口：`http://127.0.0.1:8070/?source=qa`
- 统计后台：`http://127.0.0.1:8070/admin/`（账号 `admin`，密码为上面设置的 `ANALYTICS_ADMIN_PASSWORD`）

## 运行自动化检查

```powershell
python scripts/check_all.py
```

## 线上架构（腾讯云广州轻量服务器 `101.33.203.232`）

- 静态页面：`/var/www/qiuzhao-30/index.html` → `https://101.33.203.232/qiuzhao-30/`
- 统计服务：`/srv/qiuzhao-analytics/server.py`（systemd `qiuzhao-analytics.service`，仅监听 `127.0.0.1:8070`，SQLite 存于 `/srv/qiuzhao-analytics/data/analytics.sqlite3`）
- Nginx 反向代理：`/qiuzhao-30/analytics/` → `http://127.0.0.1:8070/analytics/`
- 统计后台地址：`https://101.33.203.232/qiuzhao-30/analytics/admin/`（Basic Auth 密码保存在服务器 `/etc/qiuzhao-analytics.env`）
