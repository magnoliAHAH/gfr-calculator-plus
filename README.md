# gfr-calculator-plus — CDSS Pilot

Поддержка решений по почечному дозированию антимикробных препаратов (ванкомицин, амикацин, колистин).
Пилот, не SaMD. **Seed-дозировки обязательно утверждает клинический фармаколог до пилота.**

## Статус

| Часть | Состояние |
|---|---|
| Клиническое ядро, fail-safe, аудит с HMAC-цепочкой | готово, протестировано |
| Multi-tenancy (RLS), JWT, RBAC, онбординг организации, смена временного пароля | готово, протестировано |
| Админка (препараты, версии правил, пользователи, CSV), дашборд | готово (API + UI) |
| Frontend (React): login, calculate, audit, admin, dashboard, `/demo` | готово, 22 E2E зелёных |
| Docker-compose (postgres + migrate + api + ui), Makefile, smoke | готово, проверено |
| Kubernetes-манифесты | отменено заказчиком |
| Architecture diagram, pitch deck, `openapi.expected.yaml` + CI, k6 | **не сделано** |

## Запуск (3 команды)

```bash
cp .env.example .env        # заполнить пароли и секреты: openssl rand -hex 32
docker compose up -d --build
make smoke                  # SUPER_ADMIN_EMAIL/PASSWORD из .env должны быть в окружении
```

Интерфейс: `http://localhost` (порт `UI_PORT`), демо без входа: `/demo`. nginx проксирует `/api`, `/docs`, `/redoc`.
Прямой доступ к API (`/metrics` для Prometheus, `/health`) — только с localhost, порт `API_PORT` (8000);
через UI адрес `/metrics` наружу не отдаётся.

## Архитектура

### Компоненты

```mermaid
flowchart LR
    U[Браузер] -->|HTTP :80| N
    subgraph Docker Compose
        N["ui: nginx 1.27<br/>статика React + прокси"] -->|"/api, /docs, /redoc, /openapi.json, /health"| A
        A["api: FastAPI + Uvicorn<br/>:8000"]
        M["migrate (init-контейнер)<br/>alembic upgrade head + seed"]
        P[("postgres 16<br/>RLS, триггеры")]
    end
    A -->|"пул cdss_app<br/>(без BYPASSRLS, RLS действует)"| P
    A -->|"пул владельца схемы<br/>(super_admin, онбординг)"| P
    M -->|владелец схемы| P
    PR[Prometheus] -.->|"/metrics, только localhost:8000"| A
```

| Сервис | Что делает |
|---|---|
| `ui` | Собранный React-фронтенд отдаётся nginx. Он же проксирует `/api/`, `/docs`, `/redoc`, `/openapi.json`, `/health` на `api`. `/metrics` наружу не отдаётся (404). |
| `api` | FastAPI-приложение, префикс API — `/api/v1`. Стартует только после успешного `migrate`; healthcheck — `/health/ready` (проверяет БД). |
| `migrate` | Одноразовый контейнер: миграции Alembic, затем идемпотентный seed (системная организация, `super_admin` из `.env`, опционально демо-организация). |
| `postgres` | Единственное хранилище: пользователи, препараты, версии правил, аудит. Данные в томе `pg_data`. |

### Слои бэкенда (`backend/app`)

| Слой | Модули | Назначение |
|---|---|---|
| HTTP | `routers/*`, `demo.py`, `main.py` | Маршруты, валидация (Pydantic), права по ролям (`deps.require_roles`). |
| Клиническое ядро | `clinical/*` | Чистая логика без БД и HTTP: формулы (Cockcroft-Gault, CKD-EPI 2021), выбор веса, подбор брекета, округление, fail-safe. На вход правила и данные пациента, на выход рекомендация или исключение `FailSafe`. |
| Аудит | `audit.py` | Добавление записей в HMAC-цепочку и её проверка. |
| Доступ к данным | `db.py` | Два пула соединений и транзакции с tenant-контекстом. Запросы — SQL через `sqlalchemy.text`, ORM-моделей нет. |
| Безопасность | `security.py`, `deps.py` | bcrypt, JWT, текущий пользователь, RBAC. |
| Сервисные | `rules_service.py`, `rules_csv.py`, `seeding.py`, `dashboard_metrics.py`, `metrics.py`, `errors.py` | Версии правил, импорт/экспорт CSV, seed, метрики дашборда и Prometheus, ошибки RFC 7807 с `correlation_id`. |

### Путь запроса на расчёт дозы

1. Фронтенд шлёт `POST /api/v1/calculate` с заголовком `Authorization: Bearer <JWT>`.
2. `get_current_user` проверяет токен и **перечитывает пользователя из БД** на каждом запросе: деактивация и смена роли действуют сразу. `require_roles` проверяет роль.
3. Открывается транзакция `tx(org_id)`: в неё пишется `app.organization_id` (из токена и БД, не из запроса), и PostgreSQL через RLS показывает только строки этой организации.
4. Загружаются препарат и активные правила дозирования, вызывается `clinical.engine.calculate`.
5. Результат — рекомендация или **fail-safe** (штатный исход, HTTP 200: расчёт заблокирован с указанием причины).
6. В той же транзакции результат дописывается в аудит (`audit.append_record`).
7. Врач принимает, переопределяет или отклоняет рекомендацию: `POST /audit/{id}/decision` создаёт **новую** запись аудита `record_type='decision'`, ссылающуюся на расчёт (`parent_audit_id`).

Режим `/demo` использует то же клиническое ядро на seed-правилах, но **не обращается к БД и не пишет в аудит**.

### Мультитенантность и роли

- Каждая строка принадлежит организации (`organization_id`). На таблицах включён **Row-Level Security**, политика сравнивает `organization_id` с `app.organization_id` транзакции.
- API работает под ролью БД `cdss_app` без `BYPASSRLS`. Под владельцем схемы (RLS обходится) работают только `super_admin`, онбординг организаций, seed и миграции.
- Вход ищет пользователя по email через `SECURITY DEFINER`-функцию `auth_lookup_user`: на этапе входа организация ещё неизвестна.
- Роли: `super_admin`, `org_admin`, `pharmacist`, `physician`, `auditor`. Права проверяются на бэкенде независимо от интерфейса. `physician` видит в аудите только свои записи.

### Аудит и целостность

- Таблица `audit_log` **append-only**: триггер БД запрещает `UPDATE` и `DELETE`.
- Каждая запись хранит `prev_hash` и `record_hash = HMAC-SHA256(HMAC_KEY, prev_hash | канонический JSON полей)`. Цепочка своя у каждой организации (`chain_id = org_<id>`).
- Запись сериализуется на уровне организации: транзакционный `pg_advisory_xact_lock` плюс `SELECT … FOR UPDATE` по `audit_chain_tip`. Это защищает от гонок при нескольких экземплярах API.
- `GET /audit/chain/verify` и `GET /audit/{id}/verify` пересчитывают цепочку и возвращают `valid` и `first_invalid_id`. Если `HMAC_KEY` изменить, проверка старых записей перестанет проходить.
- Правила дозирования (`dosage_rules`) тоже защищены триггером: новая версия закрывает старую (`retired_at`), а не изменяет её.

### Аутентификация

- Пароли: bcrypt (cost 12). Временный пароль при приглашении показывается один раз, при первом входе нужно сменить пароль (`must_change_password`).
- JWT (HS256) без refresh-токенов, срок жизни `JWT_TTL_HOURS` (по умолчанию 24 ч). Секреты `JWT_SECRET` и `HMAC_KEY` обязаны быть не короче 16 символов, иначе API отвечает `503`.
- Фронтенд хранит токен в `sessionStorage`. При ответе 401 сессия сбрасывается, кэш запросов очищается.
- Для кнопки Authorize в Swagger используется `/api/v1/auth/token` (форма OAuth2), для интерфейса — `/api/v1/auth/login` (JSON).

### Фронтенд (`frontend/src`)

- Страницы (`pages/`): вход, расчёт, аудит (список и деталь), препараты и правила, пользователи, дашборд, демо, смена пароля.
- Контракт с бэкендом: `make gen-api` выгружает `frontend/openapi.json`, `openapi-typescript` генерирует `api/schema.d.ts`, `openapi-fetch` даёт типизированный клиент. Изменение API без перегенерации ломает сборку.
- Доступ к экранам (`auth/permissions.ts`) и маршруты (`App.tsx`) повторяют матрицу ролей бэкенда. Все строки интерфейса лежат в `i18n/ru.json`.

## Используемые технологии

| Область | Технологии |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic 2 и pydantic-settings, SQLAlchemy 2 (Core, SQL через `text`), psycopg 3, Alembic, PyJWT, bcrypt, python-multipart (OAuth2-форма и загрузка CSV), prometheus-client |
| База данных | PostgreSQL 16: Row-Level Security, триггеры, `SECURITY DEFINER`-функции, advisory-блокировки |
| Frontend | React 18, TypeScript 5, Vite 5, Tailwind CSS 3, Radix UI (Dialog, Slot), class-variance-authority, clsx, tailwind-merge, TanStack Query 5, React Router 6, React Hook Form, sonner (уведомления), openapi-fetch и openapi-typescript |
| Инфраструктура | Docker и Docker Compose, nginx 1.27, Node 20 (сборка фронтенда), Makefile |
| Тесты | pytest, pytest-cov, httpx (backend); Vitest (unit), Playwright и axe-core (E2E и доступность WCAG A/AA) |
| Наблюдаемость | Prometheus-метрики (`/metrics`), структурные JSON-логи, `correlation_id` в каждой ошибке и заголовке `X-Correlation-ID`, `/health` и `/health/ready` |
| Стандарты | RFC 7807 (ProblemDetails) для ошибок, OpenAPI 3 (Swagger UI на `/docs`, ReDoc на `/redoc`), HMAC-SHA256 для цепочки аудита |

Примечание: `PyYAML` указан в `backend/requirements.txt`, но в коде не импортируется.


## Тесты

```bash
# Backend: unit + интеграционные (в реальном PostgreSQL)
docker run -d --name cdss-test-pg -e POSTGRES_USER=cdss -e POSTGRES_PASSWORD=cdss \
  -e POSTGRES_DB=cdss_test -p 55432:5432 postgres:16-alpine
cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
DATABASE_URL=postgresql+psycopg://cdss:cdss@localhost:55432/cdss_test alembic upgrade head
python -m pytest tests --cov=app

# Frontend: типы + unit + сборка
make test-ui

# E2E (Playwright + axe-core, WCAG A/AA) против поднятого стека (make up)
E2E_SUPER_EMAIL=... E2E_SUPER_PASSWORD=... make test-e2e
```

Без БД интеграционные тесты пропускаются. Backend: 203 теста, покрытие 96%. Frontend: 16 unit + 22 E2E.

## Разработка фронтенда

После любого изменения API: `make gen-api` (выгружает `frontend/openapi.json` и перегенерирует
`frontend/src/api/schema.d.ts`). Все строки интерфейса — в `frontend/src/i18n/ru.json`; несуществующий
ключ — ошибка компиляции. Версии зависимостей подобраны под Node 20.9 (Vite 5, Tailwind 3,
`@axe-core/playwright` 4.10).

## Отклонения от ТЗ (и почему)

1. **Аудит append-only.** Решение врача — отдельная запись `record_type='decision'` со ссылкой
   `parent_audit_id`. В ТЗ решение пишется `UPDATE`-ом в ту же строку, но оно входит в хеш, и
   проверка цепочки всегда показывала бы разрыв. UPDATE/DELETE запрещены триггером.
2. **Цепочка на организацию** (`chain_id = org_<id>`), а не одна `default`: иначе RLS не даёт
   организации проверить цепочку, в которой перемешаны чужие записи.
3. **Хеш покрывает больше полей**, чем перечислено в ТЗ (тип записи, parent, новая доза, `decision_at`).
4. **HMAC-ключ только в env** (в ТЗ 1.3 «в БД», в 8.4 «в env»).
5. **Логин и RLS:** поиск пользователя по email — через `SECURITY DEFINER`-функцию `auth_lookup_user`.
   API работает под ролью `cdss_app` без BYPASSRLS; `super_admin` — под владельцем схемы.
6. **Схема:** добавлены `loading_dose_per_kg` (колистин, день 1), `min/max_age_years`,
   `pregnancy_contraindicated` (ТЗ требует эти проверки, но колонок не даёт), `calc_duration_ms`
   (метрики p50/p95), `must_change_password`. Две доп. причины fail-safe: `missing_weight`,
   `invalid_anthropometry`.
7. **Seed:** шаг округления ванкомицина и амикацина 50 мг (в ТЗ по умолчанию 250 — demo-сценарии
   1350 и 1050 мг иначе недостижимы). `max_daily_dose_mg` у ванкомицина **не задан**: лимит
   2000 мг/сут из ТЗ противоречит demo-сценарию 1 (1350 мг q12h = 2700 мг/сут). Решить фармакологу.
8. Тест CKD-EPI — регрессионный (значения зафиксированы по реализации), независимой сверки с
   калькулятором NKF не было. Коэффициент возраста `0.9938` по ТЗ (в старом `main.py` был `0.9931`).
9. Временный пароль возвращается в ответе API один раз; письма в пилоте не отправляются.
