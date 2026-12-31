"""Open a local review page for an existing fiction project."""

import argparse
import json
import sqlite3
import sys
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

from review_data import Project, ReviewStore, SNAPSHOT_ID, compare


ASSETS = Path(__file__).resolve().parents[1] / "assets" / "review"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/review.css": ("review.css", "text/css; charset=utf-8"),
    "/review.js": ("review.js", "text/javascript; charset=utf-8"),
}


class ReviewApp:
    def __init__(self, project):
        self.project = project
        self.store = ReviewStore(project)
        self.opened = OrderedDict()
        self.lock = Lock()

    def open(self, ref):
        if ref.startswith("snapshot/"):
            version = ref.removeprefix("snapshot/")
            if not SNAPSHOT_ID.fullmatch(version):
                raise ValueError("快照编号无效。")
            with self.lock:
                cached = self.opened.get(version)
            return cached if cached else self.store.snapshot(version)
        draft = self.project.manuscript(ref)
        with self.lock:
            self.opened[draft.id] = draft
            self.opened.move_to_end(draft.id)
            if len(self.opened) > 32:
                self.opened.popitem(last=False)
        return draft

    def document(self, ref, reply_target=""):
        draft = self.open(ref)
        text = draft.text
        history = self.store.history(draft.work)
        current = next((item for item in history if item["id"] == draft.id), {})
        options = [
            {
                "ref": "snapshot/" + item["id"],
                "label": item["name"] + (" · 已审 " if item["reviewed_at"] else " · 快照 ")
                + item["sha256"][:7],
                "reviewed": bool(item["reviewed_at"]),
                "has_notes": bool(item["has_notes"]),
            }
            for item in history if item["id"] != draft.id
        ]
        baseline = next((option["ref"] for option in options if option["reviewed"]), "")
        options.extend(
            {
                "ref": item["ref"],
                "label": item["name"] + (" · 版本稿" if item["ref"].startswith("draft/") else " · 归档"),
            }
            for item in self.project.prior_files(draft)
        )
        notes = self.store.notes(draft.id, reply_target or draft.id)
        for note in notes:
            note["placement"] = [note["start_pos"], note["end_pos"]]
        return {
            "id": draft.id,
            "sha256": draft.sha256,
            "name": draft.name,
            "work": draft.work,
            "text": text,
            "characters": sum(not c.isspace() for c in text),
            "reviewed": bool(current.get("reviewed_at")),
            "notes": notes,
            "options": options,
            "baseline": baseline,
        }

    def diff(self, old_ref, new_ref):
        old, new = self.open(old_ref), self.open(new_ref)
        if old.work != new.work:
            raise ValueError("请选择同一事件或章节的版本。")
        result = compare(old.text, new.text)
        result.update({"old_id": old.id, "old_name": old.name, "new_name": new.name})
        return result


class ReviewServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, app):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.host_header = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.host_header}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_data(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, data, status=200):
        self.send_data(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json", status)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host_header:
            self.send_json({"error": "请从脚本给出的网址打开审稿页。"}, 403)
            return
        route = urlsplit(self.path)
        app = self.server.app
        query = parse_qs(route.query)
        try:
            if route.path in STATIC:
                file, content_type = STATIC[route.path]
                self.send_data((ASSETS / file).read_bytes(), content_type)
            elif route.path == "/api/files":
                self.send_json({"project": app.project.name, "files": app.project.buffer_files()})
            elif route.path == "/api/document":
                self.send_json(app.document(query.get("ref", [""])[0], query.get("reply_target", [""])[0]))
            elif route.path == "/api/diff":
                self.send_json(app.diff(query.get("old", [""])[0], query.get("new", [""])[0]))
            else:
                self.send_json({"error": "没有这个页面。"}, 404)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.send_json({"error": str(error)}, 400)

    def do_POST(self):
        if self.headers.get("Host") != self.server.host_header or self.headers.get("Origin") != self.server.url:
            self.send_json({"error": "请在本地审稿页内操作。"}, 403)
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json({"error": "需要 JSON 请求。"}, 415)
            return
        app = self.server.app
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1_000_000:
                raise ValueError("批注请求大小无效。")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("批注请求格式无效。")
            if self.path in ("/api/note", "/api/review"):
                version = data.get("version")
                if not isinstance(version, str):
                    raise ValueError("稿件版本无效。")
                draft = app.open("snapshot/" + version)
                if self.path == "/api/note":
                    note_id = app.store.save_note(draft, data)
                    self.send_json({"id": note_id})
                else:
                    if type(data.get("reviewed")) is not bool:
                        raise ValueError("审阅状态无效。")
                    app.store.finish(draft, data["reviewed"])
                    self.send_json({"reviewed": data["reviewed"]})
            elif self.path == "/api/note-state":
                if not isinstance(data.get("id"), str):
                    raise ValueError("批注编号无效。")
                app.store.set_state(data["id"], data.get("state"))
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "没有这个操作。"}, 404)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.send_json({"error": str(error)}, 400)


def main():
    parser = argparse.ArgumentParser(description="在浏览器里审阅小说项目缓冲区。")
    parser.add_argument("project", type=Path, help="作品目录或含缓冲区的正文目录")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--file", metavar="缓冲稿文件名", help="启动审稿页并选中指定的缓冲稿")
    action.add_argument("--feedback", nargs="?", const="", metavar="文件名、版本ID或编号", help="只输出指定稿件的待复核批注")
    action.add_argument("--snapshot", metavar="版本ID", help="输出审阅快照的原始字节")
    action.add_argument("--record", nargs=2, metavar=("新缓冲稿文件名", "说明JSON"), help="给新版本登记逐条改稿说明")
    parser.add_argument("--port", type=int, default=0, help="本地端口，默认自动选择")
    parser.add_argument("--no-browser", action="store_true", help="只启动本地服务并显示地址")
    args = parser.parse_args()
    try:
        project = Project(args.project)
        app = ReviewApp(project)
        if args.feedback is not None:
            data = app.store.feedback(args.feedback)
            sys.stdout.buffer.write(json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n")
        elif args.snapshot:
            sys.stdout.buffer.write(app.open("snapshot/" + args.snapshot).raw)
        elif args.record:
            name, file = args.record
            draft = project.manuscript("buffer/" + name)
            entries = json.loads(Path(file).read_text(encoding="utf-8-sig"))
            app.store.save_replies(draft, entries)
            print(f"已为 {draft.name} 记录 {len(entries)} 条改稿说明。")
        else:
            if args.file and not any(item["name"] == args.file for item in project.buffer_files()):
                raise ValueError("缓冲区没有此文件，请指定完整文件名（含扩展名）。")
            with ReviewServer(args.port, app) as server:
                url = server.url + "/" + ("?" + urlencode({"file": args.file}) if args.file else "")
                print(url, flush=True)
                if not args.no_browser:
                    Thread(target=webbrowser.open_new_tab, args=(url,), daemon=True).start()
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except (ValueError, OverflowError, OSError, sqlite3.Error) as error:
        parser.exit(1, f"审稿页：{error}\n")


if __name__ == "__main__":
    main()
