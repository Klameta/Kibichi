.PHONY: up down seed build test lint redteam load evaluate infra-check

up:
	docker compose up --build

down:
	docker compose down

seed:
	@echo "No seed data is configured in this scaffold."

build:
	npm run build
	python -m pip install -e services/api -e services/voice_worker -e services/geo_worker -e tools/synth -e tools/redteam -e packages/crypto-py
	python -m compileall -q services tools packages/crypto-py

test: build
	npm test
	python -m pip install -e "packages/crypto-py[test]"
	python -m pytest packages/crypto-py/tests --import-mode=importlib
	python -m unittest discover -s tests -p "test_*.py" -v
	python -m unittest discover -s services/api/tests -v
	python -m unittest discover -s services/voice_worker/tests -v
	python -m unittest discover -s services/geo_worker/tests -v
	python -m unittest discover -s tools/synth/tests -v

lint:
	npm run lint
	python -m compileall -q services tools packages/crypto-py

redteam:
	docker compose exec -T api python -m kibichi_redteam --health-url http://127.0.0.1:8000/healthz

load:
	k6 run tests/load/k6/stack.js

evaluate:
	python -m pip install -e services/api -e tools/synth -e tools/redteam
	python tools/evaluate.py --seed 42 --calls 500

infra-check:
	tofu -chdir=infra fmt -check -recursive
	tofu -chdir=infra init -backend=false -input=false
	tofu -chdir=infra validate
	tofu -chdir=infra test
	tflint --chdir=infra --init
	tflint --chdir=infra
	trivy config --exit-code 1 --severity HIGH,CRITICAL infra
	tofu -chdir=infra/gcp fmt -check -recursive
	tofu -chdir=infra/gcp init -backend=false -input=false
	tofu -chdir=infra/gcp validate
	tofu -chdir=infra/gcp test
	tflint --chdir=infra/gcp --init
	tflint --chdir=infra/gcp
