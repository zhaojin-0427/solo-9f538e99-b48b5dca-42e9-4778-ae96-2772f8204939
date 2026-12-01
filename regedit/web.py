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

from . import logic, schedule, service, store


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
        conn = get_conn()
        ch = store.fetch_chapter(conn, cid)
        if ch is None:
            abort(404)
        refs = [
            (loc, str(ref))
            for loc, ref in logic.collect_refs(store.chapter_as_lists(ch))
        ]
        versions = store.list_versions(conn, cid)
        active_temp = store.active_temporary_version(conn, cid)
        checkouts = store.list_checkouts(conn, cid)
        # ?start=... 时展示班组预览
        preview = None
        start_raw = request.args.get("start", "").strip()
        if start_raw:
            try:
                preview = service.preview(conn, cid, start_raw)
            except ValueError as e:
                flash(str(e), "error")
        return render_template(
            "chapter.html",
            ch=ch,
            refs=refs,
            versions=versions,
            active_temp=active_temp,
            checkouts=checkouts,
            preview=preview,
        )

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

    # ---------- 编校员：签发常规版 / 临时版，改期与撤回 ----------

    @app.post("/chapters/<int:cid>/sign/regular")
    def sign_regular(cid: int):
        try:
            vid = service.sign_regular(get_conn(), cid)
        except ValueError as e:
            flash(f"签发未执行：{e}", "error")
        else:
            flash(f"已把当前现稿签为常规版（版本 #{vid}），条段与引用已原样保留。", "ok")
        return redirect(url_for("chapter", cid=cid))

    @app.post("/chapters/<int:cid>/sign/temporary")
    def sign_temporary(cid: int):
        try:
            vid = service.sign_temporary(
                get_conn(),
                cid,
                request.form.get("start", ""),
                request.form.get("end", ""),
            )
        except ValueError as e:
            flash(f"临时版签发未执行：{e}", "error")
        else:
            flash(f"已签为临时版（版本 #{vid}），每章仅排一份，可改期或撤回。", "ok")
        return redirect(url_for("chapter", cid=cid))

    @app.post("/versions/<int:vid>/reschedule")
    def reschedule(vid: int):
        conn = get_conn()
        version = store.fetch_version(conn, vid)
        if version is None:
            abort(404)
        cid = version["chapter_id"]
        try:
            service.reschedule_temporary(
                conn, vid, request.form.get("start", ""), request.form.get("end", "")
            )
        except ValueError as e:
            flash(f"改期未执行：{e}", "error")
        else:
            flash("临时版已改期，立即生效，无需班组重新确认。", "ok")
        return redirect(url_for("chapter", cid=cid))

    @app.post("/versions/<int:vid>/withdraw")
    def withdraw(vid: int):
        conn = get_conn()
        version = store.fetch_version(conn, vid)
        if version is None:
            abort(404)
        cid = version["chapter_id"]
        try:
            service.withdraw_temporary(conn, vid)
        except ValueError as e:
            flash(f"撤回未执行：{e}", "error")
        else:
            flash("临时版已撤回，立即生效；已领用记录与快照保留。", "ok")
        return redirect(url_for("chapter", cid=cid))

    # ---------- 班组：开工时间预览、确认领用、取回全文 ----------

    @app.get("/chapters/<int:cid>/checkout")
    def checkout_page(cid: int):
        """按开工时间取回当时领用的全文（重领 / 重启后入口）。"""
        conn = get_conn()
        ch = store.fetch_chapter(conn, cid)
        if ch is None:
            abort(404)
        start_raw = request.args.get("start", "").strip()
        record = None
        if start_raw:
            try:
                moment = schedule.parse_dt(start_raw, "开工时间")
            except ValueError as e:
                flash(str(e), "error")
            else:
                record = store.fetch_checkout_by_start(conn, cid, moment)
                if record is None:
                    flash(f"开工时间 {moment} 尚无领用记录。", "error")
                else:
                    record = record | {
                        "version": store.fetch_version(conn, record["version_id"])
                    }
        return render_template(
            "checkout.html", ch=ch, start_raw=start_raw, record=record
        )

    @app.post("/chapters/<int:cid>/preview")
    def preview(cid: int):
        # 预览结果通过章页 ?start=... 展示，刷新可复现
        return redirect(
            url_for("chapter", cid=cid, start=request.form.get("start", "").strip())
        )

    @app.post("/chapters/<int:cid>/checkout/confirm")
    def confirm_checkout(cid: int):
        conn = get_conn()
        start_raw = request.form.get("start", "")
        try:
            result = service.confirm_checkout(conn, cid, start_raw)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("chapter", cid=cid, start=start_raw))
        vid = result["version"]["id"]
        if result["created"]:
            flash(
                f"开工 {result['start_at']} 已记领用（版本 #{vid}，"
                f"{'临时版' if result['version']['kind'] == 'temporary' else '常规版'}）。",
                "ok",
            )
        else:
            flash(
                f"开工 {result['start_at']} 已领用过（同章同一开工时间只领一份），"
                f"取回首次入账的版本 #{vid} 全文。",
                "ok",
            )
        return redirect(url_for("checkout_page", cid=cid, start=result["start_at"]))

    return app
