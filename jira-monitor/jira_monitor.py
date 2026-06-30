#!/usr/bin/env python3
"""Jira Task Monitor — detect and display new Jira issues since last run."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from requests.auth import HTTPBasicAuth

AGENT_DIR = Path(__file__).resolve().parent
STATE_FILE = AGENT_DIR / "seen_issues.json"
ENV_FILE = AGENT_DIR / ".env"

DEFAULT_JQL = "project = {project} ORDER BY created DESC"
DEFAULT_FIELDS = ["summary", "issuetype", "status", "assignee", "priority", "created", "updated"]


# ── credentials ──────────────────────────────────────────────────────────────

def _load_env() -> None:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip())


def _get_creds() -> tuple[str, str, str, str]:
    _load_env()
    email = os.environ.get("JIRA_EMAIL", "").strip()
    token = os.environ.get("JIRA_API_TOKEN", "").strip()
    base = os.environ.get("JIRA_BASE_URL", "https://mariamgrigoryan0503.atlassian.net").strip().rstrip("/")
    project = os.environ.get("JIRA_PROJECT", "KAN").strip()
    if not email or not token:
        print(
            "ERROR: JIRA_EMAIL and JIRA_API_TOKEN must be set in jira-monitor/.env\n"
            "  Generate a token at: https://id.atlassian.com/manage-profile/security/api-tokens",
            file=sys.stderr,
        )
        sys.exit(1)
    return email, token, base, project


# ── state ─────────────────────────────────────────────────────────────────────

def _load_state() -> dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"seen": [], "last_check": None}


def _save_state(state: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# ── Jira API ──────────────────────────────────────────────────────────────────

def _search(email: str, token: str, base: str, jql: str, max_results: int = 100) -> list[dict[str, Any]]:
    url = f"{base}/rest/api/3/search/jql"
    auth = HTTPBasicAuth(email, token)
    headers = {"Accept": "application/json", "Content-Type": "application/json"}

    all_issues: list[dict[str, Any]] = []
    next_page_token: str | None = None

    while True:
        body: dict[str, Any] = {
            "jql": jql,
            "maxResults": min(max_results, 100),
            "fields": DEFAULT_FIELDS,
        }
        if next_page_token:
            body["nextPageToken"] = next_page_token

        r = requests.post(url, headers=headers, json=body, auth=auth, timeout=30)
        if r.status_code == 401:
            print("ERROR: Jira rejected credentials (401). Check JIRA_EMAIL / JIRA_API_TOKEN.", file=sys.stderr)
            sys.exit(1)
        if r.status_code == 400:
            print(f"ERROR: Bad JQL query — {r.text}", file=sys.stderr)
            sys.exit(1)
        r.raise_for_status()

        data = r.json()
        issues = data.get("issues", [])
        all_issues.extend(issues)

        next_page_token = data.get("nextPageToken")
        if not next_page_token or data.get("isLast", True) or not issues:
            break
        if len(all_issues) >= max_results:
            break

    return all_issues


def _fetch_one(email: str, token: str, base: str, issue_key: str) -> dict[str, Any]:
    url = f"{base}/rest/api/3/issue/{issue_key}"
    auth = HTTPBasicAuth(email, token)
    headers = {"Accept": "application/json"}
    r = requests.get(url, headers=headers, params={"fields": "*all", "expand": "names"}, auth=auth, timeout=30)
    r.raise_for_status()
    return r.json()


# ── formatting ────────────────────────────────────────────────────────────────

def _fmt_issue(issue: dict[str, Any], base_url: str) -> str:
    key = issue.get("key", "?")
    f = issue.get("fields") or {}
    summary = f.get("summary") or "(no summary)"
    itype = (f.get("issuetype") or {}).get("name", "—")
    status = (f.get("status") or {}).get("name", "—")
    priority = (f.get("priority") or {}).get("name", "—")
    assignee = (f.get("assignee") or {}).get("displayName", "не назначено")
    created_raw = f.get("created") or ""
    created = created_raw[:10] if created_raw else "—"
    url = f"{base_url}/browse/{key}"
    return (
        f"[{key}] {summary}\n"
        f"  Тип: {itype} | Приоритет: {priority} | Назначено: {assignee}\n"
        f"  Создано: {created} | Статус: {status}\n"
        f"  🔗 {url}"
    )


def _fmt_issue_detail(data: dict[str, Any], base_url: str) -> str:
    key = data.get("key", "?")
    f = data.get("fields") or {}
    lines = [
        f"=== {key}: {f.get('summary', '')} ===",
        f"Тип:       {(f.get('issuetype') or {}).get('name', '—')}",
        f"Статус:    {(f.get('status') or {}).get('name', '—')}",
        f"Приоритет: {(f.get('priority') or {}).get('name', '—')}",
        f"Назначено: {(f.get('assignee') or {}).get('displayName', 'не назначено')}",
        f"Репортер:  {(f.get('reporter') or {}).get('displayName', '—')}",
        f"Создано:   {(f.get('created') or '')[:19].replace('T', ' ')}",
        f"Обновлено: {(f.get('updated') or '')[:19].replace('T', ' ')}",
        f"Due date:  {f.get('duedate') or '—'}",
        f"🔗 {base_url}/browse/{key}",
    ]
    desc_field = f.get("description")
    if isinstance(desc_field, dict):
        from _adf import adf_to_text  # optional helper
        try:
            lines.append(f"\nОписание:\n{adf_to_text(desc_field)[:2000]}")
        except ImportError:
            lines.append("\n(Описание: ADF-формат, запусти с --issue для полного вывода)")
    elif isinstance(desc_field, str) and desc_field.strip():
        lines.append(f"\nОписание:\n{desc_field[:2000]}")
    return "\n".join(lines)


# ── commands ──────────────────────────────────────────────────────────────────

def cmd_check(args: argparse.Namespace) -> None:
    email, token, base, project = _get_creds()
    state = _load_state()
    seen_set: set[str] = set(state.get("seen") or [])

    jql = args.jql or DEFAULT_JQL.format(project=project)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    issues = _search(email, token, base, jql, max_results=200)
    new_issues = [iss for iss in issues if iss.get("key") not in seen_set]

    if not new_issues:
        print(f"✅ Новых задач нет. Последняя проверка: {now_str}")
    else:
        sep = "─" * 45
        print(f"🆕 НОВЫЕ ЗАДАЧИ — {now_str}")
        print(sep)
        # group by priority if many
        if len(new_issues) > 5:
            by_priority: dict[str, list] = {}
            for iss in new_issues:
                p = (iss.get("fields") or {}).get("priority") or {}
                pname = p.get("name") or "None"
                by_priority.setdefault(pname, []).append(iss)
            order = ["Highest", "High", "Medium", "Low", "Lowest", "None"]
            for pname in order:
                group = by_priority.get(pname, [])
                if not group:
                    continue
                print(f"\n▸ {pname} ({len(group)})")
                for iss in group:
                    print(_fmt_issue(iss, base))
                    print()
        else:
            for iss in new_issues:
                print(_fmt_issue(iss, base))
                print()
        print(sep)
        print(f"Итого новых: {len(new_issues)}")

    # update state
    all_keys = [iss.get("key") for iss in issues if iss.get("key")]
    seen_set.update(all_keys)
    state["seen"] = sorted(seen_set)
    state["last_check"] = now_str
    _save_state(state)


def cmd_issue(args: argparse.Namespace) -> None:
    email, token, base, _ = _get_creds()
    data = _fetch_one(email, token, base, args.issue)
    print(_fmt_issue_detail(data, base))


def cmd_reset(args: argparse.Namespace) -> None:
    _save_state({"seen": [], "last_check": None})
    print("✅ Состояние сброшено. Следующий запуск покажет все текущие задачи как новые.")


def cmd_list(args: argparse.Namespace) -> None:
    email, token, base, project = _get_creds()
    jql = args.jql or DEFAULT_JQL.format(project=project)
    issues = _search(email, token, base, jql, max_results=50)
    if not issues:
        print("Задач не найдено.")
        return
    state = _load_state()
    seen_set = set(state.get("seen") or [])
    print(f"Всего задач по JQL: {len(issues)}\n")
    for iss in issues:
        key = iss.get("key", "?")
        marker = "  " if key in seen_set else "🆕"
        f = iss.get("fields") or {}
        summary = (f.get("summary") or "")[:80]
        status = (f.get("status") or {}).get("name", "—")
        print(f"{marker} [{key}] {summary}  ({status})")


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Jira Task Monitor — показывает новые задачи с момента последней проверки",
    )
    sub = parser.add_subparsers(dest="cmd")

    p_check = sub.add_parser("check", help="Проверить новые задачи (по умолчанию)")
    p_check.add_argument("--jql", help="Кастомный JQL-запрос")

    p_issue = sub.add_parser("issue", help="Детали конкретной задачи")
    p_issue.add_argument("issue", help="Ключ задачи, например KAN-42")

    sub.add_parser("reset", help="Сбросить список виденных задач")

    p_list = sub.add_parser("list", help="Список всех задач (маркер 🆕 = новая)")
    p_list.add_argument("--jql", help="Кастомный JQL-запрос")

    args = parser.parse_args()

    if args.cmd == "issue":
        cmd_issue(args)
    elif args.cmd == "reset":
        cmd_reset(args)
    elif args.cmd == "list":
        cmd_list(args)
    else:
        # default: check
        check_ns = argparse.Namespace(jql=getattr(args, "jql", None))
        cmd_check(check_ns)


if __name__ == "__main__":
    main()
