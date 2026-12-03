"""Промпты для Claude Code и разбор его ответа."""
from __future__ import annotations

import json
import re

from shared.config import FULL_ACCESS, HOME
from shared.schemas import for_ai

SCHEMA = """{
 "title":"короткое название","summary":"2–3 предложения: что это и для кого",
 "cards":[{"id":"kebab-id","layer":0,"category":"platform|frontend|backend|database|engine|ai|auth|hosting|tools|assets|other","name":"технология","why":"одно предложение","alternatives":["…","…"]}],
 "links":[{"from":"кто-вызывает","to":"кого-вызывают","label":"REST /api/x, SQL, WebSocket…","kind":"http|ws|sql|queue|sdk|file|cdn"}],
 "setups":[{"id":"min","title":"Минимальный","summary":"…","users":"до 100 в день","monthlyCost":"$0","capacityRps":20,"baseLatencyMs":300,"choices":{"card-id":"технология или —"}},{"id":"mid",…},{"id":"max",…}],
 "endpoints":[{"group":"Авторизация","method":"POST","path":"/api/auth/login","desc":"…","auth":false,"flow":["client","api","db","api","client"]}],
 "warnings":[{"severity":"critical|high|medium|low","type":"security|architecture|performance|cost|reliability","title":"…","detail":"в чём риск","fix":"как исправить","cards":["card-id"]}]
}"""

RULES = """Правила для JSON: 6–14 карточек; layer 0 клиент, 1 вход/API/авторизация, 2 логика/сервисы/ИИ, 3 данные/инфраструктура.
links — кто кого вызывает, только существующие id, каждая карточка хотя бы в одной связи.
setups — ровно три (min, mid, max) с реалистичными capacityRps и baseLatencyMs; choices — технология каждой карточки в этом сетапе («—», если не нужна).
endpoints — 6–20 основных запросов, СГРУППИРОВАННЫХ по group (Авторизация, Пользователи, Контент, Админка, Файлы…); flow — путь запроса по id туда и обратно; auth — нужна ли авторизация. Нет бэкенда — пустой массив.
warnings — 3–8 реальных рисков ИМЕННО этого проекта: уязвимости (OWASP: инъекции, авторизация/IDOR, загрузка файлов, секреты, CORS, rate limit, XSS), проблемы архитектуры (единая точка отказа, узкие места, нет кэша/очередей/бэкапов/мониторинга), стоимость.
Сохраняй id существующих карточек. Предпочитай бесплатные и open-source решения."""


LOGIC_SCHEMA = """{
 "modules":[{"id":"kebab-id","card":"id карточки архитектуры","name":"AuthService","kind":"ui|controller|service|model|repo|job|lib|config",
   "purpose":"одно предложение","files":["относительный/путь/к/файлу.py"],"data":["User","Session"],
   "functions":[{"name":"login","signature":"login(email, password) -> Token","purpose":"…","steps":["шаг 1","шаг 2"],
                 "calls":["users-repo.get_by_email"],"errors":["401 неверный пароль"]}]}]
}"""

LOGIC_RULES = """Логика кода — КАЖДЫЙ пункт архитектуры раскрыт: для каждой карточки 1–4 модуля, у модуля 1–6 ключевых функций.
steps — реальный алгоритм по шагам (3–7 коротких шагов, с проверками и обработкой ошибок). calls — "module-id.function" или "module-id".
files — где этот модуль лежит (или будет лежать) в проекте. Не выдумывай чужие id карточек."""

DEVOPS_SCHEMA = """{
 "currency":"USD","updated":"ГГГГ-ММ-ДД",
 "tiers":[{"id":"min","title":"Минимальный","monthlyUsd":0,"users":"до 1 000 в месяц","rps":20,"p95Ms":450,"uptime":"~99%","coldStart":"да, до 30 с",
   "services":[{"card":"id карточки","provider":"Render","plan":"Free","priceUsd":0,"limits":"512 МБ RAM, засыпает через 15 мин","url":"https://…/pricing"}],
   "notes":["что ограничивает этот уровень"]},{"id":"mid",…},{"id":"max",…}],
 "pipeline":[{"step":"CI/CD","tool":"GitHub Actions","priceUsd":0,"note":"2000 мин/мес бесплатно"}],
 "sources":[{"title":"Render — Pricing","url":"https://render.com/pricing"}]
}"""

DEVOPS_RULES = """Ровно три уровня: min — ЦЕЛЬ $0 (только бесплатные тарифы и free tier; если где-то без денег никак — объясни в notes и поставь минимальную цену),
mid — разумный продакшен для небольшого бизнеса, max — высокая нагрузка и отказоустойчивость.
Цены — АКТУАЛЬНЫЕ: найди их через веб-поиск (WebSearch/WebFetch) на официальных страницах тарифов, в долларах в месяц, и укажи источники в sources.
monthlyUsd — сумма priceUsd всех сервисов уровня. rps/p95Ms/users — реалистичная ожидаемая производительность для этой архитектуры на этих тарифах.
В services — каждая карточка архитектуры, которой нужен хостинг или платный сервис (БД, хранилище, CDN, ИИ-API, почта, мониторинг).
Учитывай, как VR Stack Builder реально разворачивает (кнопки в мире DevOps): весь docker-compose целиком на ПК пользователя
(Cloudflare Quick Tunnel, $0, работает пока ПК включён) или на бесплатной ВМ Oracle Cloud Always Free ($0; ARM A1 или AMD E2.1.Micro
с 1 ГБ — проверь актуальные лимиты). Для min предпочитай именно такой вариант «всё в одной ВМ», а не россыпь free tier'ов,
которые засыпают или удаляют данные (напиши об этом в limits)."""

PLAN_RULE = """РЕЖИМ ПЛАНА. Сейчас ты ничего не меняешь: не правишь файлы, не запускаешь команды, меняющие систему, и НЕ выдаёшь блоки stack-json/logic-json/devops-json.
• Если сообщение — вопрос или обсуждение, которое не требует изменений, просто ответь (коротко, до ~6 предложений).
• Если для выполнения нужно ЛЮБОЕ изменение (архитектура, логика, цены, файлы проекта, команды на ПК) — составь план и верни его в блоке:
```plan
Цель: …
1. … (что именно изменится)
2. …
Затронет: архитектуру / логику / файлы …
```
Перед блоком — одна короткая фраза. План — конкретные шаги, без воды. Пользователь подтвердит план, и тогда ты его выполнишь."""


def is_ro(p: dict) -> bool:
    return bool((p.get("meta") or {}).get("readonly"))


def access_line(p: dict) -> str:
    if is_ro(p):
        return ("Проект импортирован ТОЛЬКО ДЛЯ ЧТЕНИЯ: читай и анализируй файлы сколько нужно, но не изменяй, не создавай и не удаляй "
                "ничего в папке проекта и не запускай команды, которые его меняют.")
    if FULL_ACCESS:
        return (f"У тебя полный доступ к компьютеру пользователя (Windows, домашняя папка {HOME}): файлы, команды, программы. "
                "Перед необратимыми действиями (удаление, перезапись важного, отправка данных наружу) сначала спроси.")
    return "Не изменяй файлы без явной просьбы."


def worlds_context(p: dict) -> str:
    m = p.get("meta") or {}
    logic = m.get("logic") or {}
    mods = [{"id": x.get("id"), "card": x.get("card"), "name": x.get("name"), "functions": [f.get("name") for f in x.get("functions") or []]}
            for x in logic.get("modules") or []]
    tiers = [{"id": t.get("id"), "monthlyUsd": t.get("monthlyUsd"), "services": [f"{s.get('provider')} {s.get('plan')}" for s in t.get("services") or []]}
             for t in (m.get("devops") or {}).get("tiers") or []]
    return (f"Архитектура: {json.dumps(for_ai(p['board']), ensure_ascii=False)}\n"
            f"Выбранный сетап: {p['board'].get('activeSetup', 'mid')}\n"
            f"Логика кода (кратко): {json.dumps(mods, ensure_ascii=False) if mods else 'ещё нет'}\n"
            f"DevOps (кратко): {json.dumps(tiers, ensure_ascii=False) if tiers else 'ещё нет'}")


def header(p: dict) -> str:
    git = "" if is_ro(p) else "Проект под Git: VR Stack Builder сам делает коммит после каждого твоего шага — сам не коммить.\n"
    return (f"[VR Stack Builder] Ты — Claude, архитектор и разработчик. Пользователь говорит с тобой голосом из VR-шлема или пишет с ПК.\n"
            f"Проект: «{p['title']}». Рабочая папка: {p['workDir']}\n{access_line(p)}\n{git}"
            f"Отвечай по-русски, по делу и коротко, если не просят подробно.")


def blocks_help() -> str:
    return f"""Если меняется архитектура — В КОНЦЕ ответа блок ```stack-json``` с ПОЛНЫМ JSON проекта по схеме:
{SCHEMA}
{RULES}
Если меняется логика кода — блок ```logic-json``` с ПОЛНЫМ JSON логики по схеме:
{LOGIC_SCHEMA}
{LOGIC_RULES}
Если архитектура появилась впервые или сильно изменилась — дай ОБА блока (stack-json и logic-json). Если ничего из этого не меняется — блоки не добавляй."""


def plan_prompt(p: dict, text: str, card_id: str | None) -> str:
    card = next((c for c in p["board"]["cards"] if c["id"] == card_id), None)
    sel = f"\nПользователь выделил карточку: {card['id']} («{card['name']}»)" if card else ""
    return f"{header(p)}\n\n{PLAN_RULE}\n\n{worlds_context(p)}{sel}\n\nСообщение пользователя:\n{text}"


def exec_prompt(p: dict, plan: dict) -> str:
    return (f"{header(p)}\n\nПользователь ПОДТВЕРДИЛ план — выполни его полностью.\nИсходная просьба: {plan.get('request', '')}\n"
            f"План:\n{plan.get('plan', '')}\n\n{blocks_help()}\n\n{worlds_context(p)}")


def analyze_prompt(p: dict) -> str:
    return f"""{header(p)}

Пользователь импортировал существующий проект. Изучи его (ТОЛЬКО ЧТЕНИЕ — ничего не меняй): структуру папок, package.json / requirements / Dockerfile,
точки входа, маршруты API, модели данных, вызовы между частями, конфиги деплоя.
Затем: 3–6 предложений — что это за проект и как он устроен, и ОБА блока: ```stack-json``` (реальная архитектура проекта, endpoints — реальные маршруты,
warnings — реальные проблемы и уязвимости, найденные в коде) и ```logic-json``` (модули с реальными путями files и ключевыми функциями).
{blocks_help()}"""


def logic_prompt(p: dict) -> str:
    return f"""{header(p)}

Распиши логику кода для текущей архитектуры (по каждой карточке). Если в папке проекта уже есть код — опирайся на него (только чтение).
Ответ: одна короткая фраза и блок ```logic-json```.
{LOGIC_SCHEMA}
{LOGIC_RULES}

{worlds_context(p)}"""


def devops_prompt(p: dict) -> str:
    return f"""{header(p)}

Подбери хостинг и инфраструктуру для этой архитектуры в трёх уровнях и посчитай цены. Файлы проекта не меняй.
{DEVOPS_RULES}
Ответ: 2–4 предложения (главный вывод: сколько стоит каждый уровень и что ограничивает бесплатный) и блок ```devops-json```:
{DEVOPS_SCHEMA}

{worlds_context(p)}"""


def implement_plan_prompt(p: dict, spec: str) -> str:
    return f"""{header(p)}

{PLAN_RULE}

Пользователь хочет, чтобы ты написал код проекта по промпту сборки ниже. Составь план реализации (обязательно блок ```plan```):
этапы, какие папки и файлы появятся, какие зависимости поставишь, как проверишь (тесты, запуск).

Промпт сборки:
{spec[:30000]}"""


def implement_prompt(p: dict, plan: dict, spec: str) -> str:
    return f"""{header(p)}

Пользователь ПОДТВЕРДИЛ план реализации — выполни его в рабочей папке {p['workDir']}.
План:
{plan.get('plan', '')}

Работай поэтапно; перед каждым крупным шагом пиши одну короткую строку, что делаешь. Закрой риски из раздела «Безопасность».
Установи зависимости и прогони тесты. В конце — README.md на русском (как запустить) и короткий отчёт: что сделано, как запустить, что осталось.
Пиши код так, чтобы его без правок можно было поднять в контейнерах (DevOps сделает это отдельно, в папке deploy/):
порт и адреса сервисов — из переменных окружения (PORT, DATABASE_URL…), у API есть GET /health, фронт ходит на API по
относительному пути (/api) или через переменную, данные — в БД/хранилище, а не в локальных файлах, миграции запускаются командой.
Папку deploy/ не создавай и не трогай — её ведёт DevOps.

Промпт сборки:
{spec[:30000]}"""


def spec_prompt(p: dict) -> str:
    return f"""[VR Stack Builder] Составь полное техническое задание (Markdown, по-русски) для проекта «{p['title']}» с учётом всей нашей переписки.
{worlds_context(p)}
Структура: # Название; ## Идея и цель; ## Платформа и ограничения; ## Стек (таблица); ## Архитектура (кто кого вызывает, mermaid-диаграмма);
## Сетапы и цены (таблица min/mid/max); ## API (по группам); ## Логика модулей; ## Безопасность и риски; ## Функциональные требования (MVP отмечен);
## Нефункциональные; ## Модель данных; ## Структура проекта; ## Этапы MVP → v1 → дальше; ## Инструкции для ИИ-разработчика.
Ответь ТОЛЬКО Markdown-документом, без вступления и без JSON-блоков. Не используй инструменты."""


def build_prompt(p: dict) -> str:
    """Промпт сборки — собирается из всех миров без участия ИИ (мгновенно и детерминированно)."""
    b, m = p["board"], p.get("meta") or {}
    cards = {c["id"]: c for c in b["cards"]}
    act = b.get("activeSetup", "mid")
    L = [f"# {p['title']} — промпт для сборки", "", b.get("summary", ""), "",
         "Ты — ведущий разработчик. Реализуй проект строго по описанию ниже. Работай поэтапно, после каждого этапа — проверка (запуск/тесты).", "",
         "## Архитектура (стек)", "| Компонент | Технология | Зачем | Слой |", "|---|---|---|---|"]
    for c in b["cards"]:
        L.append(f"| {c['id']} | {c['name']} | {c.get('why', '')} | {c.get('layer', '')} |")
    L += ["", "## Кто кого вызывает"] + [f"- {l['from']} → {l['to']}: {l.get('label', '')} ({l.get('kind', '')})" for l in b["links"]]
    if b.get("endpoints"):
        L += ["", "## API"]
        groups: dict[str, list] = {}
        for e in b["endpoints"]:
            groups.setdefault(e.get("group") or "Прочее", []).append(e)
        for g, es in groups.items():
            L.append(f"### {g}")
            L += [f"- `{e['method']} {e['path']}` — {e.get('desc', '')}{' 🔒' if e.get('auth') else ''}  (путь: {' → '.join(e.get('flow') or [])})" for e in es]
    mods = (m.get("logic") or {}).get("modules") or []
    if mods:
        L += ["", "## Логика кода"]
        for x in mods:
            L.append(f"### {x.get('name')} ({x.get('kind', '')}) — компонент «{cards.get(x.get('card'), {}).get('name', x.get('card'))}»")
            if x.get("purpose"):
                L.append(x["purpose"])
            if x.get("files"):
                L.append("Файлы: " + ", ".join(f"`{f}`" for f in x["files"]))
            for f in x.get("functions") or []:
                L.append(f"- **{f.get('signature') or f.get('name')}** — {f.get('purpose', '')}")
                L += [f"  {i + 1}. {st}" for i, st in enumerate(f.get("steps") or [])]
                if f.get("calls"):
                    L.append("  вызывает: " + ", ".join(f["calls"]))
                if f.get("errors"):
                    L.append("  ошибки: " + "; ".join(f["errors"]))
    tiers = (m.get("devops") or {}).get("tiers") or []
    sel = next((t for t in tiers if t.get("id") == act), None)
    if tiers:
        L += ["", "## Инфраструктура и цены", "| Уровень | $/мес | Пользователи | RPS | p95 |", "|---|---|---|---|---|"]
        L += [f"| {t.get('title', t.get('id'))}{' ✅' if t is sel else ''} | {t.get('monthlyUsd')} | {t.get('users', '')} | {t.get('rps', '')} | {t.get('p95Ms', '')} мс |" for t in tiers]
        if sel:
            L += ["", f"Разворачиваем уровень «{sel.get('title')}»:"]
            L += [f"- {s.get('card')}: {s.get('provider')} {s.get('plan')} — ${s.get('priceUsd')}/мес ({s.get('limits', '')})" for s in sel.get("services") or []]
    if b.get("warnings"):
        L += ["", "## Безопасность и риски — обязательно закрыть"]
        L += [f"- [{w['severity']}] {w['title']}: {w.get('detail', '')} → {w.get('fix', '')}" for w in b["warnings"]]
    L += ["", "## Требования к результату", "- Код в рабочей папке проекта, понятная структура папок, конфиги через .env (+ .env.example).",
          "- Тесты на ключевую логику, README.md на русском: как запустить локально и как задеплоить на выбранный уровень.",
          "- В конце — короткий отчёт: что сделано, что осталось."]
    return "\n".join(L)


BLOCK_RE = {k: re.compile(rf"```{k}-json\s*([\s\S]*?)```") for k in ("stack", "logic", "devops", "deploy", "deploy-plan")}
PLAN_RE = re.compile(r"```plan\s*([\s\S]*?)```")


def extract_blocks(text: str) -> tuple[str, dict, list[str], str | None]:
    """(текст для чата, {stack|logic|devops: dict}, ошибки, план или None)."""
    out: dict = {}
    errs: list[str] = []
    display = text
    for k, rx in BLOCK_RE.items():
        m = rx.search(display)
        if not m:
            continue
        display = display.replace(m.group(0), "")
        raw = m.group(1)
        try:
            out[k] = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        except ValueError as e:
            errs.append(f"{k}-json: {e}")
    if "stack" not in out and not any(e.startswith("stack") for e in errs):
        m = re.search(r"```json\s*(\{[\s\S]*?\"cards\"[\s\S]*?)```", display)
        if m:
            display = display.replace(m.group(0), "")
            try:
                out["stack"] = json.loads(m.group(1))
            except ValueError as e:
                errs.append(f"stack-json: {e}")
    plan = None
    pm = PLAN_RE.search(display)
    if pm:
        plan = pm.group(1).strip()
        display = display.replace(pm.group(0), "")
    return display.strip(), out, errs, plan


def extract_board(text: str):  # совместимость
    d, out, errs, _ = extract_blocks(text)
    return d, out.get("stack"), (errs[0] if errs else None)


def _tier(p: dict) -> dict | None:
    act = p["board"].get("activeSetup", "mid")
    return next((t for t in ((p.get("meta") or {}).get("devops") or {}).get("tiers") or [] if t.get("id") == act), None)


def deploy_plan_prompt(p: dict) -> str:
    t = _tier(p) or {}
    svcs = "\n".join(f"- {s.get('card')}: {s.get('provider')} {s.get('plan')} (${s.get('priceUsd')}/мес)" for s in t.get("services") or [])
    return f"""{header(p)}

{PLAN_RULE}

Пользователь хочет подготовить проект к развёртыванию (DevOps) на выбранном уровне «{t.get('title', p['board'].get('activeSetup'))}» (~${t.get('monthlyUsd', '?')}/мес):
{svcs}
Изучи код в папке проекта и составь план (обязательно блок ```plan```): какие файлы появятся (Dockerfile, docker-compose, CI/CD — GitHub Actions,
конфиги провайдеров: render.yaml / vercel.json / fly.toml и т.п., .env.example, healthcheck, DEPLOY.md с пошаговой инструкцией),
какие переменные окружения и секреты понадобятся, как проверишь сборку локально. Сам ничего не разворачивай в облаке и не создавай аккаунты."""


def deploy_prompt(p: dict, plan: dict) -> str:
    t = _tier(p) or {}
    return f"""{header(p)}

Пользователь ПОДТВЕРДИЛ план развёртывания — выполни его в папке {p['workDir']} для уровня «{t.get('title', '')}».
План:
{plan.get('plan', '')}

Сделай конфиги и CI, проверь сборку (docker build, если Docker установлен), секреты — только через переменные окружения (в .env.example без значений).
НЕ создавай аккаунты, не плати и не публикуй в облако — это сделает пользователь сам по DEPLOY.md (пошагово, по-русски, с ссылками на тарифы).
В конце — короткий отчёт: какие файлы созданы и что пользователю сделать руками."""
