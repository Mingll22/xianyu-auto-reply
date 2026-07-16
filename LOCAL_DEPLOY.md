# xianyu-auto-reply 本地 Docker 开发环境

## 访问地址

http://127.0.0.1:9000/

## 容器

- name: xianyu-frontend
- name: xianyu-backend-web
- name: xianyu-websocket
- name: xianyu-scheduler
- name: xianyu-mysql
- name: xianyu-redis

## 镜像

- frontend: `xianyu-auto-reply-frontend:dev`
- backend-web: `xianyu-auto-reply-backend-web:dev`
- websocket: `xianyu-auto-reply-websocket:dev`
- scheduler: `xianyu-auto-reply-scheduler:dev`
- mysql: `registry.cn-shanghai.aliyuncs.com/zhinian-software/xianyu-mysql:8.0`
- redis: `registry.cn-shanghai.aliyuncs.com/zhinian-software/xianyu-redis:7-alpine`

## 端口

- frontend: `9000 -> 9000`
- backend-web: `8089 -> 8089`
- websocket: `8090 -> 8090`
- scheduler: `8091 -> 8091`

## 数据卷

当前使用的是 Docker named volumes，不是宿主机绑定目录：

- `mysql_data`
- `redis_data`
- `backend_web_logs`
- `websocket_logs`
- `scheduler_logs`
- `static-files`
- `backup-files`
- `browser_data`

> 如果需要改成宿主机目录挂载，再单独调整 compose 文件或改用 `docker run` 方式。

## 常用命令

查看状态：

```bash
docker ps --filter name=xianyu-
```

查看日志：

```bash
docker logs -f --tail=200 xianyu-frontend
docker logs -f --tail=200 xianyu-backend-web
docker logs -f --tail=200 xianyu-websocket
docker logs -f --tail=200 xianyu-scheduler
```

重启：

```bash
docker restart xianyu-frontend xianyu-backend-web xianyu-websocket xianyu-scheduler
```

停止：

```bash
docker stop xianyu-frontend xianyu-backend-web xianyu-websocket xianyu-scheduler
```

删除容器：

```bash
docker rm -f xianyu-frontend xianyu-backend-web xianyu-websocket xianyu-scheduler xianyu-mysql xianyu-redis
```

升级镜像：

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

## 登录说明

如系统需要扫码、验证码或闲鱼登录验证，必须人工处理。不要做验证码绕过。
