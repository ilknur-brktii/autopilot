"""Sinks deliver items somewhere. In dry-run mode they log what they would do instead."""
from __future__ import annotations

import csv
import json
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List

from . import http
from .context import JobContext
from .registry import sink
from .templating import render, render_batch


def _extra(ctx: JobContext, items: List[dict]) -> dict:
    return {
        "job": ctx.name,
        "count": len(items),
        "new_count": len(ctx.changes["new"]),
        "changed_count": len(ctx.changes["changed"]),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "time": datetime.now().strftime("%H:%M"),
    }


def _message(cfg: Dict, ctx: JobContext, items: List[dict]) -> str:
    return render_batch(
        cfg.get("header", "{job}: {count} item(s)"),
        cfg.get("template", "- {title}"),
        items,
        cfg.get("footer", ""),
        _extra(ctx, items),
        int(cfg.get("max_items", 30)),
    )


@sink("telegram")
def telegram(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    """
    token: ${TELEGRAM_BOT_TOKEN}
    chat_id: ${TELEGRAM_CHAT_ID}
    header: "Price drops ({count})"
    template: "{title}: {previous_price} -> {price}\n{link}"
    """
    if not items and not cfg.get("send_empty"):
        return "skipped (no items)"
    text = _message(cfg, ctx, items)
    if ctx.dry_run:
        ctx.log.info("[dry-run] telegram message:\n%s", text)
        return "dry-run"
    url = f"https://api.telegram.org/bot{cfg['token']}/sendMessage"
    # Telegram caps messages at 4096 characters.
    for start in range(0, len(text), 4000):
        try:
            http.post(url, json={"chat_id": cfg["chat_id"], "text": text[start:start + 4000],
                                 "disable_web_page_preview": True})
        except Exception as exc:  # the URL contains the bot token, so never re-raise it as-is
            status = getattr(getattr(exc, "response", None), "status_code", None)
            raise RuntimeError(f"Telegram delivery failed ({status or type(exc).__name__})") from None
    return f"sent {len(items)} item(s)"


@sink("email")
def email(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    """
    smtp_host: smtp.gmail.com
    smtp_port: 587
    username: ${SMTP_USER}
    password: ${SMTP_PASSWORD}      # use an app password, never your main one
    to: [you@example.com]
    subject: "{job} report {date}"
    """
    if not items and not cfg.get("send_empty"):
        return "skipped (no items)"
    body = _message(cfg, ctx, items)
    subject = render(cfg.get("subject", "{job}: {count} item(s)"), _extra(ctx, items))
    if ctx.dry_run:
        ctx.log.info("[dry-run] email '%s':\n%s", subject, body)
        return "dry-run"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg.get("from", cfg["username"])
    to = cfg["to"] if isinstance(cfg["to"], list) else [a.strip() for a in str(cfg["to"]).split(",") if a.strip()]
    msg["To"] = ", ".join(to)
    msg.set_content(body)
    with smtplib.SMTP(cfg.get("smtp_host", "smtp.gmail.com"), int(cfg.get("smtp_port", 587)), timeout=30) as s:
        s.starttls()
        s.login(cfg["username"], cfg["password"])
        s.send_message(msg)
    return f"emailed {len(to)} recipient(s)"


@sink("csv")
def csv_sink(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    """path: output/prices.csv   mode: append | overwrite   timestamp: true"""
    if not items:
        return "skipped (no items)"
    path = Path(cfg["path"])
    rows = [dict(r, collected_at=datetime.now().isoformat(timespec="seconds")) if cfg.get("timestamp", True) else dict(r)
            for r in items]
    rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
    if ctx.dry_run:
        ctx.log.info("[dry-run] would write %d row(s) to %s", len(rows), path)
        return "dry-run"
    path.parent.mkdir(parents=True, exist_ok=True)
    new_fields = list(dict.fromkeys(k for r in rows for k in r))
    existing_rows: List[dict] = []
    fieldnames = new_fields
    if cfg.get("mode", "append") == "append" and path.exists():
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            existing_fields = list(reader.fieldnames or [])
            missing = [f for f in new_fields if f not in existing_fields]
            if not missing:
                with path.open("a", newline="", encoding="utf-8") as out:
                    csv.DictWriter(out, fieldnames=existing_fields, extrasaction="ignore").writerows(rows)
                return f"wrote {len(rows)} row(s)"
            # New columns appeared: rewrite the file once so the header matches every row.
            existing_rows = list(reader)
            fieldnames = existing_fields + missing
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(existing_rows + rows)
    tmp.replace(path)
    return f"wrote {len(rows)} row(s)"


@sink("json")
def json_sink(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    """path: output/latest.json"""
    path = Path(cfg["path"])
    clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in items]
    if ctx.dry_run:
        ctx.log.info("[dry-run] would write %d item(s) to %s", len(clean), path)
        return "dry-run"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"job": ctx.name, "generated": datetime.now().isoformat(timespec="seconds"),
                                "items": clean}, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return f"wrote {len(clean)} item(s)"


@sink("sheets")
def sheets(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    """
    Append rows to a Google Sheet with a service account (pip install "autopilot[sheets]").
      spreadsheet_id: 1AbC...
      worksheet: Prices
      columns: [collected_at, title, price, link]
      credentials_env: GOOGLE_SERVICE_ACCOUNT_JSON   # env var holding the JSON key
    Share the sheet with the service account's email address first.
    """
    if not items:
        return "skipped (no items)"
    cols = cfg.get("columns") or [k for k in items[0] if not k.startswith("_")]
    now = datetime.now().isoformat(timespec="seconds")
    rows = [[now if c == "collected_at" else ("" if r.get(c) is None else r.get(c)) for c in cols] for r in items]
    if ctx.dry_run:
        ctx.log.info("[dry-run] would append %d row(s) to sheet %s", len(rows), cfg.get("spreadsheet_id"))
        return "dry-run"
    try:
        import gspread
    except ImportError as exc:
        raise RuntimeError('Google Sheets support needs: pip install "autopilot[sheets]"') from exc
    creds = json.loads(os.environ[cfg.get("credentials_env", "GOOGLE_SERVICE_ACCOUNT_JSON")])
    gc = gspread.service_account_from_dict(creds)
    ws = gc.open_by_key(cfg["spreadsheet_id"]).worksheet(cfg.get("worksheet", "Sheet1"))
    if not ws.row_values(1):
        ws.append_row(cols)
    ws.append_rows(rows, value_input_option="USER_ENTERED")
    return f"appended {len(rows)} row(s)"


@sink("console")
def console(items: List[dict], cfg: Dict, ctx: JobContext) -> str:
    print(_message(cfg, ctx, items))
    return f"printed {len(items)} item(s)"
