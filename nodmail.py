#!/usr/bin/env python3
"""nodmail - small IMAP reader CLI (stdlib only).

Credentials come from the environment:
  IMAP_HOST (default: imap.mail.me.com)
  IMAP_PORT (default: 993)
  IMAP_USER
  IMAP_PASSWORD

Commands:
  nodmail test
  nodmail recent [--n 15] [--mailbox INBOX]
  nodmail search "text" [--n 15] [--since YYYY-MM-DD] [--mailbox INBOX]
  nodmail read UID [--max 20000] [--mailbox INBOX]
  nodmail unread [--mailbox INBOX]

Output is JSON on stdout.
"""
import argparse
import email
import email.header
import email.utils
import imaplib
import json
import os
import re
import sys


def env(name, default=None):
    v = os.environ.get(name, default)
    if v is None or v == "":
        sys.stderr.write("missing env %s\n" % name)
        sys.exit(2)
    return v


def connect():
    host = os.environ.get("IMAP_HOST") or "imap.mail.me.com"
    port = int(os.environ.get("IMAP_PORT") or "993")
    user = env("IMAP_USER")
    password = env("IMAP_PASSWORD")
    M = imaplib.IMAP4_SSL(host, port)
    M.login(user, password)
    return M


def decode_header_value(raw):
    if raw is None:
        return ""
    try:
        parts = email.header.decode_header(raw)
        out = []
        for chunk, charset in parts:
            if isinstance(chunk, bytes):
                out.append(chunk.decode(charset or "utf-8", errors="replace"))
            else:
                out.append(chunk)
        return " ".join("".join(out).split())
    except Exception:
        return str(raw)


def snippet(msg, limit=280):
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                try:
                    text = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                    break
                except Exception:
                    continue
    else:
        try:
            text = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", errors="replace"
            )
        except Exception:
            text = ""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def body_text(msg, limit=20000):
    if msg.is_multipart():
        texts = []
        html = ""
        for part in msg.walk():
            if part.get_filename():
                continue
            ct = part.get_content_type()
            if ct == "text/plain":
                try:
                    texts.append(
                        part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", errors="replace"
                        )
                    )
                except Exception:
                    pass
            elif ct == "text/html" and not html:
                try:
                    html = part.get_payload(decode=True).decode(
                        part.get_content_charset() or "utf-8", errors="replace"
                    )
                except Exception:
                    pass
        text = "\n".join(texts) if texts else re.sub(r"<[^>]+>", " ", html)
    else:
        try:
            text = msg.get_payload(decode=True).decode(
                msg.get_content_charset() or "utf-8", errors="replace"
            )
        except Exception:
            text = ""
        if msg.get_content_type() == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


def fetch_meta(M, uids):
    if not uids:
        return []
    items = []
    for uid in uids:
        typ, data = M.uid(
            "FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE)])"
        )
        raw = b""
        for part in data or []:
            if isinstance(part, tuple) and len(part) >= 2:
                raw = part[1]
                break
        msg = email.message_from_bytes(raw or b"")
        items.append(
            {
                "uid": uid.decode() if isinstance(uid, bytes) else str(uid),
                "date": decode_header_value(msg.get("Date")),
                "from": decode_header_value(msg.get("From")),
                "to": decode_header_value(msg.get("To")),
                "subject": decode_header_value(msg.get("Subject")),
            }
        )
    return items


def uid_list(M):
    typ, data = M.uid("SEARCH", None, "ALL")
    if not data or not data[0]:
        return []
    return data[0].split()


def cmd_test(M):
    typ, boxes = M.list()
    typ2, st = M.select("INBOX", readonly=True)
    count = st[0].decode() if st and st[0] else None
    typ3, data = M.uid("SEARCH", None, "UNSEEN")
    unseen = len(data[0].split()) if data and data[0] else 0
    return {
        "ok": True,
        "user": os.environ.get("IMAP_USER"),
        "mailboxes": len(boxes or []),
        "inbox_messages": count,
        "inbox_unread": unseen,
    }


def main():
    p = argparse.ArgumentParser(prog="nodmail")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("test")
    s = sub.add_parser("recent")
    s.add_argument("--n", type=int, default=15)
    s.add_argument("--mailbox", default="INBOX")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--n", type=int, default=15)
    s.add_argument("--since", default=None, help="YYYY-MM-DD")
    s.add_argument("--mailbox", default="INBOX")
    s = sub.add_parser("read")
    s.add_argument("uid")
    s.add_argument("--max", type=int, default=20000)
    s.add_argument("--mailbox", default="INBOX")
    s = sub.add_parser("unread")
    s.add_argument("--mailbox", default="INBOX")

    a = p.parse_args()
    try:
        M = connect()
    except Exception as e:
        print(json.dumps({"error": "%s: %s" % (type(e).__name__, e)}))
        sys.exit(1)

    try:
        if a.cmd == "test":
            out = cmd_test(M)
        elif a.cmd == "unread":
            M.select(a.mailbox, readonly=True)
            typ, data = M.uid("SEARCH", None, "UNSEEN")
            out = {"unread": len(data[0].split()) if data and data[0] else 0}
        elif a.cmd == "recent":
            M.select(a.mailbox, readonly=True)
            uids = uid_list(M)[-a.n :]
            out = {"messages": fetch_meta(M, uids)}
        elif a.cmd == "search":
            M.select(a.mailbox, readonly=True)
            crit = ["CHARSET", "UTF-8", "TEXT", '"%s"' % a.query.replace('"', " ")]
            if a.since:
                crit += ["SINCE", a.since]
            typ, data = M.uid("SEARCH", None, *crit)
            uids = (data[0].split() if data and data[0] else [])[-a.n :]
            out = {"messages": fetch_meta(M, uids)}
        elif a.cmd == "read":
            M.select(a.mailbox, readonly=True)
            typ, data = M.uid("FETCH", a.uid, "(RFC822)")
            raw = None
            for part in data or []:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw = part[1]
                    break
            if raw is None:
                out = {"error": "uid not found"}
            else:
                msg = email.message_from_bytes(raw)
                out = {
                    "uid": a.uid,
                    "date": decode_header_value(msg.get("Date")),
                    "from": decode_header_value(msg.get("From")),
                    "to": decode_header_value(msg.get("To")),
                    "cc": decode_header_value(msg.get("Cc")),
                    "subject": decode_header_value(msg.get("Subject")),
                    "snippet": snippet(msg),
                    "body": body_text(msg, a.max),
                    "attachments": [
                        part.get_filename()
                        for part in msg.walk()
                        if part.get_filename()
                    ],
                }
        print(json.dumps(out, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({"error": "%s: %s" % (type(e).__name__, e)}))
        sys.exit(1)
    finally:
        try:
            M.logout()
        except Exception:
            pass


if __name__ == "__main__":
    main()
