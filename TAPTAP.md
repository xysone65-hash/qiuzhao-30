# 秋招10天 · TapTap H5 登录

普通网页继续使用原存档。TapTap 包启动时先展示登录说明，验证成功后按账号区分本机存档和统计偏好。切换设备不会同步存档。匿名统计可拒绝，统计请求不带登录令牌、OpenID 或存档分区标识。

## 服务端

1. 在项目的应用配置中确认 **MiniApp ID** 和对应的 **小游戏密钥**。游戏项目编号和 Client ID 不能直接替代 MiniApp ID。密钥只通过服务器的受限环境文件或已有密钥管理服务注入，禁止放在 HTML、仓库、日志、聊天或包体中。
2. 现有 Python 服务需同时部署同版本的 `analytics/server.py` 和 `analytics/tap_auth.py`。保留原数据库和管理员配置，设置下表变量后重启服务。使用单进程多线程，进程重启后需重新登录。
3. 在 HTTPS 反向代理放行 `POST` 与 `OPTIONS` 至 `/qiuzhao-30/analytics/tap/login`、`/qiuzhao-30/analytics/tap/check` 和 `/qiuzhao-30/analytics/events`，保留 Origin、Authorization 和 Content-Type。按来源限速，禁止记录请求正文和 Authorization。允许服务端出站访问 `cloud-miniapp.tapapis.cn:443`。
4. 通过 TapTap 自测环境核对真实请求 Origin。如需收集来源信息，仅查看 Origin 字段，勿记录临时凭证。若平台不接受公网 IP、证书不匹配或网络受限，请使用已配置有效证书的自有 HTTPS 域名并重新打包。不要关闭证书验证。

| 环境变量 | 值 |
| --- | --- |
| TAP_MINI_APP_ID | 平台分配给本款小游戏的 MiniApp ID |
| TAP_MINI_APP_SECRET | 该 ID 对应的小游戏密钥 |
| TAP_H5_ORIGINS | 自测和正式 H5 页实际 HTTPS 来源，逗号分隔，含协议和非默认端口，不含路径或末尾斜线。空值默认拒绝浏览器跨域登录，禁止通配符 |

## 构建与验证

在仓库根目录使用 Python 3.10+ 和 Node 20+ 执行以下命令。

```sh
python scripts/check_all.py
python scripts/test_tap_login.py
node --test scripts/test_tap_client.cjs
python scripts/build_tap_h5.py
```

最后一条命令生成仅含根目录 index.html 的 H5 ZIP，默认服务地址沿用项目现有 HTTPS 路径。可用 `--api https://your-domain.example/qiuzhao-30/analytics/` 指向另一受控后端。不要上传整个仓库。上传开发版本后，在 TapTap 内打开自测入口。

- 初次启动需明确点击登录。验证成功后能拒绝匿名统计并正常游玩。
- 同一账号重开可读取本地进度，其他账号应看到独立进度。切换账号触发重载后需再次登录。
- 取消、断网或过期均应提示重试。每次重试使用新 code。切回前台和定时校验需同时通过客户端与服务端检查。
- 临时令牌只在内存中保留，服务端最多保留一小时。登录仅用于识别当前账号及本地存档，不能作为支付、发奖或云存档授权。
- 测试脚本使用模拟平台响应，实际 MiniApp ID、密钥、HTTPS 来源、平台回调和登录态校验均需在真机验证。服务端 checksession 使用 GET 空请求体签名。

[H5 接入](https://developer.taptap.cn/minigameapidoc/dev/engine/h5-adaptation/) · [登录态管理](https://developer.taptap.cn/minigameapidoc/dev/tutorial/open-capabilities/login-management/) · [服务端接口](https://developer.taptap.cn/minigameapidoc/dev/server/server-api/)
