# 便捷命令（需要 Docker 与 GNU make）

.PHONY: help up down logs ps rebuild seed test smoke eval web-up web-down clean

help:
	@echo "make up      启动全部服务（首次会构建镜像）"
	@echo "make down    停止服务"
	@echo "make logs    查看日志"
	@echo "make seed    导入知识库、评测用例与演示检验数据"
	@echo "make test    运行后端单元测试"
	@echo "make eval    运行 RAG 评测"
	@echo "make smoke   执行接口冒烟测试"
	@echo "make web-up  只启动独立前端（nginx 静态托管，8080 端口）"
	@echo "make web-down 停止独立前端"
	@echo "make clean   停止并清空数据卷"

up:
	docker compose up -d --build

down:
	docker compose down

web-up:
	docker compose up -d --build web

web-down:
	docker compose stop web

ps:
	docker compose ps

logs:
	docker compose logs -f --tail=100

rebuild:
	docker compose build --no-cache api worker

seed:
	docker compose exec api python scripts/seed.py --all

test:
	docker compose exec api python -m pytest -q

eval:
	docker compose exec api python scripts/seed.py --eval-run

smoke:
	bash scripts/smoke_test.sh

clean:
	docker compose down -v
