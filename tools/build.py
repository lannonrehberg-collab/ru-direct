#!/usr/bin/env python3
"""
Сборка ru-direct.json — перечня доменов, которым нужен прямой маршрут.

Логика:
  v2fly category-ru  ->  фильтры  ->  extra.list  ->  ru-direct.json

Правило приёмки (одно): в файле может быть только то, что имеет смысл
пускать напрямую с российского адреса. Всё остальное на роутере уходит
в туннель (route.final = main-out).

Запуск:
  python3 tools/build.py                        # проверка, ничего не пишет
  python3 tools/build.py --apply                # записать ru-direct.json
  python3 tools/build.py --apply --force        # игнорировать интервал
  python3 tools/build.py --apply --min-interval-days 21
  python3 tools/build.py --apply --no-rkn       # без сверки с реестром РКН
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request

# Чтобы кириллица в логах не ломалась в консоли Windows.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

V2FLY_BASE = "https://raw.githubusercontent.com/v2fly/domain-list-community/master/data/"
V2FLY_ROOT = "category-ru"
# tld-ru это domain:ru, то есть ВСЕ домены *.ru. Такой записи в нашем списке
# быть не должно: она отправила бы напрямую и заблокированные в РФ сайты.
SKIP_INCLUDES = {"tld-ru"}

RKN_URL = "https://raw.githubusercontent.com/DigneZzZ/routing/main/release/refilter-domain-full.list"

DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_JSON = os.path.join(HERE, "ru-direct.json")
STATE_JSON = os.path.join(HERE, "state.json")
BLOCK_LIST = os.path.join(HERE, "filters", "block.list")
ZONES_LIST = os.path.join(HERE, "filters", "zones.list")
EXTRA_LIST = os.path.join(HERE, "extra.list")


def log(msg):
    print(msg, flush=True)


def fetch(url, timeout=60, attempts=4):
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ru-direct-build/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            log("  ! fetch failed (%d/%d): %s" % (i + 1, attempts, e))
    raise SystemExit("не удалось скачать %s: %s" % (url, last))


def read_lines(path):
    """Список без комментариев и пустых строк, в нижнем регистре."""
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if line:
                out.append(line.lower())
    return out


def write_clash_yaml(path, domains):
    """Кладёт список в формате Clash-провайдера (behavior: domain).

    Формат: первая строка `payload:`, дальше `  - '+.домен'`. Такой файл mihomo
    скачивает по HTTP сам (type: http), поэтому роутеру не нужны локальные списки.

    Почему `+.`: у поведения `domain` запись без префикса совпадает только с самим
    доменом, а поддомены (`www.1c-bitrix.ru`) уже нет — проверено на флинте 13.12.2026.
    `+.` означает «домен и все его поддомены», это и нужно.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("payload:\n")
        for d in domains:
            f.write("  - '+.%s'\n" % d)


def collect_v2fly():
    """Разворачивает include-ы от category-ru и возвращает множество доменов."""
    cache = {}
    seen = set()
    domains = set()
    skipped = []

    def get(name):
        if name not in cache:
            cache[name] = fetch(V2FLY_BASE + name).splitlines()
        return cache[name]

    stack = [V2FLY_ROOT]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        for raw in get(name):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            line = line.split("@", 1)[0].strip()  # отбросить @attr
            line = line.split()[0] if line else ""
            if not line:
                continue
            low = line.lower()
            if low.startswith("include:"):
                inc = low[len("include:"):].strip()
                if inc in SKIP_INCLUDES:
                    skipped.append(inc)
                else:
                    stack.append(inc)
                continue
            if low.startswith("keyword:") or low.startswith("regexp:"):
                skipped.append(low.split(":", 1)[0])
                continue
            if low.startswith("full:"):
                domains.add(low[len("full:"):].strip())
                continue
            if low.startswith("domain:"):
                domains.add(low[len("domain:"):].strip())
                continue
            domains.add(low)

    log("v2fly: файлов прочитано %d, доменов собрано %d, пропущено %s"
        % (len(seen), len(domains), sorted(set(skipped)) or "—"))
    return domains


def has_blocked_ancestor(domain, rkn):
    """True, если сам домен или любой его родитель есть в реестре РКН.

    В реестре записи вида '+.example.ru' означают «домен и все поддомены»,
    поэтому проверять надо не только точное совпадение.
    """
    parts = domain.split(".")
    for i in range(len(parts) - 1):
        if ".".join(parts[i:]) in rkn:
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="записать ru-direct.json и state.json")
    ap.add_argument("--force", action="store_true", help="игнорировать минимальный интервал")
    ap.add_argument("--min-interval-days", type=int, default=0,
                    help="не пересобирать, если с прошлой сборки прошло меньше N дней")
    ap.add_argument("--no-rkn", action="store_true", help="не сверять с реестром РКН")
    ap.add_argument("--show-diff", type=int, default=25, help="сколько строк диффа показать")
    args = ap.parse_args()

    today = datetime.datetime.now(datetime.timezone.utc).date()

    # --- интервал -----------------------------------------------------------
    state = {}
    if os.path.exists(STATE_JSON):
        try:
            with open(STATE_JSON, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:  # noqa: BLE001
            state = {}

    prev = set()
    if os.path.exists(OUT_JSON):
        try:
            with open(OUT_JSON, "r", encoding="utf-8") as f:
                prev = set()
                for rule in json.load(f).get("rules", []):
                    for d in rule.get("domain_suffix", []):
                        prev.add(d.lower())
        except Exception as e:  # noqa: BLE001
            log("! не смог прочитать текущий ru-direct.json: %s" % e)

    last_build = state.get("last_build")
    if last_build and not args.force and args.min_interval_days > 0:
        try:
            d0 = datetime.date.fromisoformat(last_build)
            delta = (today - d0).days
            if delta < args.min_interval_days:
                log("прошло %d дн. с %s, минимум %d — сборка пропущена"
                    % (delta, last_build, args.min_interval_days))
                return 0
        except Exception:  # noqa: BLE001
            pass

    # --- сбор кандидатов ----------------------------------------------------
    domains = collect_v2fly()

    dropped = {"syntax": [], "block": [], "zone": [], "rkn": []}
    suspect = []

    block = {d.lower() for d in read_lines(BLOCK_LIST)}
    zones = {z.lower().lstrip(".") for z in read_lines(ZONES_LIST)}
    extra = read_lines(EXTRA_LIST)

    for d in list(domains):
        d = d.strip().rstrip(".")
        if not d or len(d) > 253 or not DOMAIN_RE.match(d):
            dropped["syntax"].append(d)
            domains.discard(d)
            continue
        if d in block:
            dropped["block"].append(d)
            domains.discard(d)
            continue
        # Только точное совпадение: голую зону выкидываем, но конкретные
        # сервисы под ней (metro.spb.ru, gorzdrav.spb.ru) остаются.
        if d in zones:
            dropped["zone"].append(d)
            domains.discard(d)
            continue

    # --- реестр РКН ---------------------------------------------------------
    if not args.no_rkn:
        try:
            rkn_txt = fetch(RKN_URL, timeout=120)
            rkn = set()
            for raw in rkn_txt.splitlines():
                line = raw.split("#", 1)[0].strip().lower()
                if not line:
                    continue
                line = line.lstrip(".").lstrip("+")
                if line.startswith("domain:"):
                    line = line[len("domain:"):]
                elif line.startswith("full:"):
                    line = line[len("full:"):]
                if line.startswith("."):
                    line = line[1:]
                if DOMAIN_RE.match(line):
                    rkn.add(line)
            # Точное совпадение с реестром — сильный сигнал, выкидываем.
            hit = sorted(domains & rkn)
            for d in hit:
                dropped["rkn"].append(d)
                domains.discard(d)

            # Попадание через родительскую зону — только предупреждение.
            # Реестр иногда блокирует зону целиком (+.com.cy), и тогда под
            # нож попадают живые российские сервисы: 2gis.com.cy с
            # российского адреса отдаёт 200 и 22 КБ. Проверено вручную.
            suspect = sorted(d for d in domains if has_blocked_ancestor(d, rkn))
            if suspect:
                log("РКН: под родительской зоной из реестра (не выкидываю, "
                    "проверить руками): %s" % suspect)
            log("РКН: в реестре %d доменов, точных совпадений: %d %s"
                % (len(rkn), len(hit), hit if hit else ""))
        except SystemExit as e:
            log("! сверка с РКН не выполнена, продолжаю без неё: %s" % e)
    else:
        log("РКН: сверка отключена (--no-rkn)")

    # --- ручные добавления --------------------------------------------------
    added_manual = 0
    for d in extra:
        d = d.strip().rstrip(".")
        if not d:
            continue
        if not DOMAIN_RE.match(d):
            log("! extra.list: пропускаю невалидное '%s'" % d)
            continue
        if d not in domains:
            domains.add(d)
            added_manual += 1

    final = sorted(domains)
    added = sorted(set(final) - prev)
    removed = sorted(prev - set(final))

    log("итог: в списке %d доменов (было %d), добавлено %d, убрано %d, из extra.list %d"
        % (len(final), len(prev), len(added), len(removed), added_manual))
    if dropped["syntax"]:
        log("  выкинуто (битой формы, %d): %s" % (len(dropped["syntax"]), dropped["syntax"][:10]))
    if dropped["block"]:
        log("  выкинуто (block.list, %d): %s" % (len(dropped["block"]), dropped["block"]))
    if dropped["zone"]:
        log("  выкинуто (зоны общего хостинга, %d): %s" % (len(dropped["zone"]), dropped["zone"]))
    if dropped["rkn"]:
        log("  выкинуто (реестр РКН, %d): %s" % (len(dropped["rkn"]), dropped["rkn"]))

    if args.show_diff and (added or removed):
        log("--- дифф с текущим файлом ---")
        for d in added[: args.show_diff]:
            log("  + %s" % d)
        if len(added) > args.show_diff:
            log("  ... ещё +%d" % (len(added) - args.show_diff))
        for d in removed[: args.show_diff]:
            log("  - %s" % d)
        if len(removed) > args.show_diff:
            log("  ... ещё -%d" % (len(removed) - args.show_diff))

    if not args.apply:
        log("режим проверки: файлы не изменены (для записи добавьте --apply)")
        return 0

    # --- запись -------------------------------------------------------------
    obj = {"version": 3, "rules": [{"domain_suffix": final}]}
    with open(OUT_JSON, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, indent=2, ensure_ascii=False))
        f.write("\n")

    # Тот же список в формате Clash-провайдера — его mihomo скачивает сам.
    write_clash_yaml(os.path.join(HERE, "lists", "ru-direct.yaml"), final)

    new_state = {
        "last_build": today.isoformat(),
        "published": len(final),
        "added": len(added),
        "removed": len(removed),
        "dropped": {k: len(v) for k, v in dropped.items()},
        "rkn_check": not args.no_rkn,
        "rkn_suspect": suspect,
    }
    with open(STATE_JSON, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(new_state, indent=2, ensure_ascii=False))
        f.write("\n")

    log("записано: %s (%d доменов)" % (OUT_JSON, len(final)))
    log("записано: lists/ru-direct.yaml (%d доменов)" % len(final))
    return 0


if __name__ == "__main__":
    sys.exit(main())
