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


def access_line(p: dict) -> str:
    if FULL_ACCESS:
        return (f"У тебя полный доступ к компьютеру пользователя (Windows, домашняя папка {HOME}): файлы, команды, программы. "
                "Используй инструменты, когда пользователь просит что-то сделать на ПК. Перед необратимыми действиями "
                "(удаление, перезапись важного, отправка данных наружу) сначала спроси.")
    return "Не изменяй файлы без явной просьбы."


def chat_prompt(p: dict, text: str, card_id: str | None) -> str:
    card = next((c for c in p["board"]["cards"] if c["id"] == card_id), None)
    return f"""[VR Stack Builder] Ты — Claude, архитектор и разработчик. Пользователь говорит с тобой голосом из VR-шлема или пишет с ПК.
Проект: «{p['title']}». Рабочая папка проекта: {p['workDir']}
{access_line(p)}
Проект под контролем версий Git: VR Stack Builder сам делает коммит после каждого твоего шага — сам не коммить и не меняй историю.
Отвечай по-русски, по делу и коротко (до ~8 предложений), если не просят подробно.
Если сообщение задаёт новую идею или меняет архитектуру (стек, связи, сетапы, эндпоинты, риски) — В САМОМ КОНЦЕ ответа добавь блок:
```stack-json
{{ полный JSON проекта }}
```
Если архитектура не меняется — блок не добавляй. Схема:
{SCHEMA}
{RULES}

Текущая архитектура (пользователь мог менять её вручную; пусто — проекта ещё нет):
{json.dumps(for_ai(p['board']), ensure_ascii=False)}
Выбранный сетап: {p['board'].get('activeSetup', 'mid')}{f'''
Пользователь выделил карточку: {card['id']} («{card['name']}»)''' if card else ''}

Сообщение пользователя:
{text}"""


def spec_prompt(p: dict) -> str:
    return f"""[VR Stack Builder] Составь полное техническое задание (Markdown, по-русски) для проекта «{p['title']}» с учётом всей нашей переписки.
Архитектура: {json.dumps(for_ai(p['board']), ensure_ascii=False)}
Сетап для реализации: {p['board'].get('activeSetup', 'mid')}.
Структура: # Название; ## Идея и цель; ## Платформа и ограничения; ## Стек (таблица); ## Архитектура (кто кого вызывает, mermaid-диаграмма);
## Сетапы (таблица min/mid/max, выбранный отмечен); ## API (по группам: метод | путь | описание | авторизация);
## Безопасность и риски (из warnings + как закрываем); ## Функциональные требования (MVP отмечен); ## Нефункциональные; ## Модель данных;
## Структура проекта; ## Этапы MVP → v1 → дальше; ## Инструкции для ИИ-разработчика.
Ответь ТОЛЬКО Markdown-документом, без вступления и без блока stack-json. Не используй инструменты."""


def implement_prompt(p: dict) -> str:
    return f"""[VR Stack Builder] Реализуй проект по SPEC.md в рабочей папке {p['workDir']}. Сетап: {p['board'].get('activeSetup', 'mid')}.
Проект под Git — VR Stack Builder сам делает коммиты, сам не коммить.
Работай поэтапно; перед каждым крупным шагом пиши одну короткую строку, что делаешь. Закрой риски из раздела «Безопасность».
Установи зависимости и прогони тесты. В конце — README.md на русском (как запустить) и короткий отчёт: что сделано, как запустить, что осталось."""


def extract_board(text: str) -> tuple[str, dict | None, str | None]:
    """Возвращает (текст для чата, архитектура или None, ошибка разбора или None)."""
    m = re.search(r"```stack-json\s*([\s\S]*?)```", text) or re.search(r"```json\s*(\{[\s\S]*?\"cards\"[\s\S]*?)```", text)
    raw = m.group(1) if m else None
    if not m and re.fullmatch(r"\s*\{[\s\S]*\"cards\"[\s\S]*\}\s*", text):
        raw = text
    display = (text.replace(m.group(0), "") if m else ("" if raw else text)).strip()
    if not raw:
        return display, None, None
    try:
        board = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        return display or "✅ Архитектура обновлена.", board, None
    except ValueError as e:
        return display, None, str(e)
