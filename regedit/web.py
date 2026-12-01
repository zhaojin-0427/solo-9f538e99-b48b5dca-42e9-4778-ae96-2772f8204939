"""Flask 网页层：录入、查看、拆条、并条。业务规则都在 service/logic 中。"""
from __future__ import annotations

import os

import markupsafe
from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

from . import logic, service, store


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=store.db_path(),
        SECRET_KEY=os.environ.get("REGEDIT_SECRET", "dev-only-secret"),
    )
    if config:
        app.config.update(config)
    store.ensure_db(app.config["DATABASE"])

    def get_conn():
        if "db" not in g:
            g.db = store.connect(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_conn(exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.template_filter("refmark")
    def refmark(text: str):
        """把 [n] / [n-m] 引用高亮显示（先转义，再包 <mark>）。"""
        esc = str(markupsafe.escape(text))
        return markupsafe.Markup(
            logic.REF_RE.sub(r'<mark class="ref">\g<0></mark>', esc)
        )

    @app.get("/")
    def index():
        chapters = store.list_chapters(get_conn())
        return render_template("index.html", chapters=chapters)

    @app.route("/chapters/new", methods=["GET", "POST"])
    def new_chapter():
        if request.method == "POST":
            title = request.form.get("title", "")
            raw = request.form.get("body", "")
            try:
                cid = service.enter_chapter(get_conn(), title, raw)
            except ValueError as e:
                flash(str(e), "error")
                return render_template("new.html", title=title, body=raw), 400
            flash("已录入并保存为现稿。", "ok")
            return redirect(url_for("chapter", cid=cid))
        return render_template("new.html", title="", body="")

    @app.get("/chapters/<int:cid>")
    def chapter(cid: int):
        ch = store.fetch_chapter(get_conn(), cid)
        if ch is None:
            abort(404)
        refs = [
            (loc, str(ref))
            for loc, ref in logic.collect_refs(store.chapter_as_lists(ch))
        ]
        return render_template("chapter.html", ch=ch, refs=refs)

    @app.post("/chapters/<int:cid>/split")
    def split(cid: int):
        try:
            k = int(request.form["article"])
            after = int(request.form["after"])
            msg = service.split_article(get_conn(), cid, k, after)
        except (KeyError, ValueError) as e:
            flash(f"拆条未执行：{e}", "error")
        else:
            flash(msg, "ok")
        return redirect(url_for("chapter", cid=cid))

    @app.post("/chapters/<int:cid>/merge")
    def merge(cid: int):
        try:
            k = int(request.form["article"])
            ok, msgs = service.merge_articles(get_conn(), cid, k)
        except (KeyError, ValueError) as e:
            flash(f"并条未执行：{e}", "error")
        else:
            for m in msgs:
                flash(m, "ok" if ok else "error")
        return redirect(url_for("chapter", cid=cid))

    return app
