#!/usr/bin/env python3
"""
Сборка lists/russia-inside.yaml — списка иностранных сайтов, которые с российского
IP не открываются (заблокированы в РФ).

ВАЖНО про названия. Два списка легко перепутать местами:
  ru-direct.yaml       — РОССИЙСКИЕ сайты. Идут напрямую (RULE-SET,ru-direct,DIRECT).
  russia-inside.yaml   — ИНОСТРАННЫЕ заблокированные сайты. Идут в туннель
                         (RULE-SET,russia-inside,Прокси).

Источник — itdoginfo/allow-domains, Russia/inside-raw.lst (тот же файл, из которого
их convert.py собирает russia_inside.srs). Один домен в строке; строка, начинающаяся
с точки (".ua"), означает зону целиком и превращается в "+.ua".

Запуск:
  python3 tools/build_inside.py            # проверить и записать
  python3 tools/build_inside.py --check    # только проверить, файл не писать
"""

import argparse
import os
import re
import sys
import urllib.request

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

URL = "https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Russia/inside-raw.lst"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "lists", "russia-inside.yaml")

DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
MIN_DOMAINS = 500
MUST_HAVE = "youtube.com"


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="только проверить, файл не писать")
    args = ap.parse_args()

    txt = fetch(URL)
    seen = set()
    bad = []
    for raw in txt.splitlines():
        line = raw.split("#", 1)[0].strip().lower()
        if not line:
            continue
        d = line.lstrip("+").lstrip(".")
        if not DOMAIN_RE.match(d):
            bad.append(line)
            continue
        # `+.` = домен и все поддомены (см. build.py: без префикса поддомены не ловятся).
        seen.add("+." + d)

    if bad:
        log("! строки с неверным форматом (первые 10): %s" % bad[:10])

    domains = sorted(seen)
    if len(domains) < MIN_DOMAINS:
        raise SystemExit("доменов мало (%d < %d) — не пишу" % (len(domains), MIN_DOMAINS))
    if ("+." + MUST_HAVE) not in seen:
        raise SystemExit("нет %s — не похоже на их список, не пишу" % MUST_HAVE)

    log("russia-inside: доменов %d, битых строк %d" % (len(domains), len(bad)))
    if args.check:
        log("режим проверки: файл не изменён")
        return 0

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("payload:\n")
        for d in domains:
            f.write("  - '%s'\n" % d)
    log("записано: lists/russia-inside.yaml (%d доменов)" % len(domains))
    return 0


if __name__ == "__main__":
    sys.exit(main())
