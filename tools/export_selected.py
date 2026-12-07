from __future__ import annotations

"""Windows GUI exporter for sycm-cli.

This is an adapter only: it invokes scripts\\tb.cmd and does not import or
modify sycm-cli internals.  All requests remain read-only.
"""

import datetime as dt
import json
import os
import queue
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from tkinter import END, BOTH, LEFT, RIGHT, Y, X, BOTTOM, TOP, VERTICAL, W, E, N, S, Canvas
from tkinter import BooleanVar, StringVar, Tk, filedialog, messagebox
from tkinter import ttk

PROJECT = Path(__file__).resolve().parents[1]
TB_CMD = PROJECT / "scripts" / "tb.cmd"


@dataclass(frozen=True)
class DataSpec:
    key: str
    label: str
    command: str
    kind: str = "page"
    needs_item: bool = False
    needs_keyword: bool = False
    needs_range: bool = True


# Keep this list aligned with `scripts\\sycm.cmd --help`.  The exporter only
# orchestrates public commands; it does not duplicate their request logic.
DATA_SPECS = [
    DataSpec("menu", "完整菜单地图", "menu", needs_range=False),
    DataSpec("consult-list", "咨询会话列表", "list", needs_range=False),
    DataSpec("consult-recent", "最近咨询会话及完整消息", "fetch-recent"),
    DataSpec("item-search", "商品搜索结果", "item-search", needs_keyword=True, needs_range=False),
    DataSpec("item-sku-list", "商品 SKU 销售明细", "item-sku-list", needs_item=True),
    DataSpec("item-flow-source", "商品流量来源", "item-flow-source", needs_item=True),
    DataSpec("item-refund", "商品退款归因", "item-refund", needs_item=True),
    DataSpec("item-360", "商品 360 综合数据", "item-360", needs_item=True),
    DataSpec("item-profile", "商品客群画像（全部维度）", "item-profile", needs_item=True),
    DataSpec("item-loss-risk", "商品潜在流失风险", "item-loss-risk", needs_item=True),
    DataSpec("item-detail", "商品详情分析", "item-detail", needs_item=True),
    DataSpec("item-price", "商品价格分析", "item-price", needs_item=True),
    DataSpec("item-title", "商品标题搜索词分析", "item-title", needs_item=True),
    DataSpec("item-bundle", "商品关联搭配", "item-bundle", needs_item=True),
    DataSpec("item-content", "商品内容种草分析", "item-content", needs_item=True),
    DataSpec("item-service", "商品服务体验", "item-service", needs_item=True),
    DataSpec("spu-list", "商品集分析", "spu-list"),
    DataSpec("item-relate", "商品连带分析", "item-relate"),
    DataSpec("video-list", "商品视频分析", "video-list"),
    DataSpec("macro-monitor", "全店商品实时大盘", "macro-monitor"),
    DataSpec("problem-alarm", "商品问题预警", "problem-alarm"),
    DataSpec("interval-analysis", "商品区间分析", "interval-analysis"),
    DataSpec("item-report", "商品诊断原始数据（item-report）", "item-report", kind="report", needs_item=True),
    DataSpec("reception-list", "旺旺咨询接待明细", "reception-list"),
    DataSpec("evaluation-list", "邀评/评价明细", "evaluation-list"),
    DataSpec("sale-shop-list", "店铺商品销售排行", "sale-shop-list"),
    DataSpec("sale-item-list", "订单销售明细", "sale-item-list"),
    DataSpec("sale-cs-list", "客服销售明细", "sale-cs-list"),
    DataSpec("inquiry-loss-list", "询单流失明细", "inquiry-loss-list"),
    DataSpec("slow-rsps-list", "慢响应明细", "slow-rsps-list"),
    DataSpec("refund-item-list", "退款商品明细", "refund-item-list"),
    DataSpec("item-list", "商品排行 / 商品 360 列表", "item-list"),
    DataSpec("cate-list", "品类 360 / 宏观品类", "cate-list"),
    DataSpec("new-product-list", "新品追踪明细", "new-product-list"),
    DataSpec("refund-all-list", "全部退款明细", "refund-all-list"),
    DataSpec("refund-origin-analysis", "退款完结来源分析", "refund-origin-analysis"),
    DataSpec("new-product-overview", "新品总览", "new-product-overview"),
    DataSpec("new-product-trend", "新品趋势", "new-product-trend"),
    DataSpec("live-guide-overview", "直播实时引导汇总", "live-guide-overview"),
    DataSpec("live-guide-trend", "直播实时引导趋势", "live-guide-trend"),
    DataSpec("preheating-metrics", "店铺预热看板指标", "preheating-metrics", needs_range=False),
    DataSpec("order-overview", "客单价/连带率汇总", "order-overview", needs_range=False),
    DataSpec("order-trend", "客单价趋势", "order-trend", needs_range=False),
    DataSpec("order-distribution", "买家客单价分布", "order-distribution", needs_range=False),
    DataSpec("order-recommend", "商品搭配推荐", "order-recommend", needs_range=False),
    DataSpec("home-overview", "首页经营概览", "home-overview", needs_range=False),
    DataSpec("home-trend", "首页经营趋势", "home-trend", needs_range=False),
    DataSpec("grow-factor", "首页增长因子", "grow-factor", needs_range=False),
    DataSpec("home-table", "首页经营多日表格", "home-table"),
]

ITEM_COMMANDS = {x.command for x in DATA_SPECS if x.needs_item}

# 时间维度：range=整段一次请求；day=逐日；week=按自然周（周一~周日）；month=按自然月。
GRANULARITIES = [
    ("range", "整段一次"),
    ("day", "按日逐日下载"),
    ("week", "按周下载"),
    ("month", "按月下载"),
]

# 记住上次的设置，下次启动可以直接开始，不需要再点一遍。
SETTINGS_PATH = PROJECT / "exports" / "_last-settings.json"


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def build_segments(start: dt.date, end: dt.date, mode: str) -> list[tuple[str, str, str]]:
    """把 [start, end] 切成若干段，返回 (标签, 起始日, 结束日)。"""
    if mode == "range" or start == end:
        return [(start.isoformat(), start.isoformat(), end.isoformat())]
    segments: list[tuple[str, str, str]] = []
    cursor = start
    while cursor <= end:
        if mode == "day":
            segment_end = cursor
        elif mode == "week":
            segment_end = min(cursor + dt.timedelta(days=6 - cursor.weekday()), end)
        else:  # month
            next_month = (cursor.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
            segment_end = min(next_month - dt.timedelta(days=1), end)
        if mode == "day":
            label = cursor.isoformat()
        elif mode == "week":
            label = f"{cursor.isoformat()}_to_{segment_end.isoformat()}"
        else:
            label = f"{cursor.year:04d}-{cursor.month:02d}"
        segments.append((label, cursor.isoformat(), segment_end.isoformat()))
        cursor = segment_end + dt.timedelta(days=1)
    return segments


def safe_name(value: str) -> str:
    value = re.sub(r"[^0-9A-Za-z._-]+", "_", value.strip())
    return value[:80] or "default"


def split_lines(value: str) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\n\r]+", value) if x.strip()]


def run_process(args: list[str], cwd: Path) -> tuple[int, str, str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        args,
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    return proc.returncode, proc.stdout, proc.stderr


class Exporter:
    def __init__(self, root: Tk, headless: bool = False) -> None:
        self.root = root
        self.root.title("sycm-cli · 勾选导出")
        self.root.geometry("980x760")
        self.root.minsize(820, 620)
        self.vars: dict[str, BooleanVar] = {}
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.running = False
        self.headless = headless
        self._build()
        self._restore_settings()
        self._drain_log()
        if headless or self.auto_start.get():
            self.root.after(300, self._start)

    def _restore_settings(self) -> None:
        saved = load_settings()
        for name in ("account", "browser", "shops", "item_id", "keyword", "start_date", "end_date", "granularity", "output"):
            value = saved.get(name)
            if isinstance(value, str) and value.strip():
                getattr(self, name).set(value)
        picked = saved.get("selected")
        if isinstance(picked, list):
            keep = set(picked)
            for key, var in self.vars.items():
                var.set(key in keep)
        if saved.get("auto_start"):
            self.auto_start.set(True)

    def _save_settings(self) -> None:
        save_settings({
            "account": self.account.get(),
            "browser": self.browser.get(),
            "shops": self.shops.get(),
            "item_id": self.item_id.get(),
            "keyword": self.keyword.get(),
            "start_date": self.start_date.get(),
            "end_date": self.end_date.get(),
            "granularity": self.granularity.get(),
            "output": self.output.get(),
            "selected": [key for key, var in self.vars.items() if var.get()],
            "auto_start": self.auto_start.get(),
        })

    def _build(self) -> None:
        root = self.root
        outer = ttk.Frame(root, padding=12)
        outer.pack(fill=BOTH, expand=True)

        form = ttk.LabelFrame(outer, text="取数范围", padding=8)
        form.pack(fill=X, side=TOP)
        self.account = StringVar()
        self.browser = StringVar()
        self.shops = StringVar()
        self.item_id = StringVar()
        self.keyword = StringVar()
        self.start_date = StringVar(value=(dt.date.today() - dt.timedelta(days=1)).isoformat())
        self.end_date = StringVar(value=(dt.date.today() - dt.timedelta(days=1)).isoformat())
        self.granularity = StringVar(value="range")
        self.auto_start = BooleanVar(value=False)
        self.output = StringVar(value=str(PROJECT / "exports"))

        fields = [
            ("账号（可空）", self.account),
            ("浏览器/插件标识（可空）", self.browser),
            ("店铺 ID（多个用逗号或换行；可空=当前默认店铺）", self.shops),
            ("商品 ID（商品数据必填；多个用逗号）", self.item_id),
            ("商品搜索关键词（选择商品搜索时填写）", self.keyword),
            ("开始日期 YYYY-MM-DD", self.start_date),
            ("结束日期 YYYY-MM-DD", self.end_date),
        ]
        for row, (label, variable) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=row // 2, column=(row % 2) * 2, sticky=W, padx=5, pady=4)
            ttk.Entry(form, textvariable=variable, width=34).grid(row=row // 2, column=(row % 2) * 2 + 1, sticky=W, padx=5, pady=4)
        ttk.Label(form, text="输出目录").grid(row=4, column=0, sticky=W, padx=5, pady=4)
        ttk.Entry(form, textvariable=self.output, width=62).grid(row=4, column=1, columnspan=2, sticky=W, padx=5, pady=4)
        ttk.Button(form, text="选择…", command=self._choose_output).grid(row=4, column=3, sticky=W, padx=5, pady=4)

        ttk.Label(form, text="时间维度").grid(row=5, column=0, sticky=W, padx=5, pady=4)
        gran_box = ttk.Frame(form)
        gran_box.grid(row=5, column=1, columnspan=3, sticky=W, padx=5, pady=4)
        for value, text in GRANULARITIES:
            ttk.Radiobutton(gran_box, text=text, value=value, variable=self.granularity).pack(side=LEFT, padx=(0, 14))

        data_frame = ttk.LabelFrame(outer, text="勾选要导出的数据项", padding=8)
        data_frame.pack(fill=BOTH, expand=True, pady=(10, 0))
        top = ttk.Frame(data_frame)
        top.pack(fill=X)
        ttk.Button(top, text="全选", command=self._select_all).pack(side=LEFT)
        ttk.Button(top, text="清空", command=self._clear_all).pack(side=LEFT, padx=6)
        ttk.Label(top, text="商品类命令需要填写商品 ID；每个店铺会单独生成文件。", foreground="#555").pack(side=LEFT, padx=12)

        scroll_host = ttk.Frame(data_frame)
        scroll_host.pack(fill=BOTH, expand=True, pady=(8, 0))
        check_canvas = Canvas(scroll_host, highlightthickness=0)
        check_canvas.pack(side=LEFT, fill=BOTH, expand=True)
        check_scroll = ttk.Scrollbar(scroll_host, orient=VERTICAL, command=check_canvas.yview)
        check_scroll.pack(side=RIGHT, fill=Y)
        check_canvas.configure(yscrollcommand=check_scroll.set)
        self.check_container = ttk.Frame(check_canvas)
        check_window = check_canvas.create_window((0, 0), window=self.check_container, anchor="nw")
        self.check_container.bind(
            "<Configure>",
            lambda _event: check_canvas.configure(scrollregion=check_canvas.bbox("all")),
        )
        check_canvas.bind(
            "<Configure>",
            lambda event: check_canvas.itemconfigure(check_window, width=event.width),
        )
        # Two columns keep the full command list usable on a normal laptop.
        for index, spec in enumerate(DATA_SPECS):
            var = BooleanVar(value=True)
            self.vars[spec.key] = var
            text = spec.label + (" 〔需商品ID〕" if spec.needs_item else "")
            ttk.Checkbutton(self.check_container, text=text, variable=var).grid(
                row=index % ((len(DATA_SPECS) + 1) // 2), column=index // ((len(DATA_SPECS) + 1) // 2), sticky=W, padx=8, pady=3
            )

        actions = ttk.Frame(outer)
        actions.pack(fill=X, pady=(10, 0))
        self.start_button = ttk.Button(actions, text="检查并开始导出", command=self._start)
        self.start_button.pack(side=LEFT)
        ttk.Checkbutton(actions, text="启动后自动开始（沿用上次设置）", variable=self.auto_start).pack(side=LEFT, padx=12)
        self.status = StringVar(value="就绪")
        ttk.Label(actions, textvariable=self.status).pack(side=LEFT, padx=12)

        log_frame = ttk.LabelFrame(outer, text="运行日志", padding=6)
        log_frame.pack(fill=BOTH, expand=True, pady=(10, 0))
        self.log = ttk.Treeview(log_frame, columns=("message",), show="headings", height=8)
        self.log.heading("message", text="消息")
        self.log.column("message", width=900)
        self.log.pack(fill=BOTH, expand=True)

    def _choose_output(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.output.get() or str(PROJECT))
        if selected:
            self.output.set(selected)

    def _select_all(self) -> None:
        for var in self.vars.values():
            var.set(True)

    def _clear_all(self) -> None:
        for var in self.vars.values():
            var.set(False)

    def _write_log(self, text: str) -> None:
        self.log_queue.put(text)

    def _drain_log(self) -> None:
        try:
            while True:
                text = self.log_queue.get_nowait()
                self.log.insert("", END, values=(text,))
                self.log.yview_moveto(1)
        except queue.Empty:
            pass
        self.root.after(120, self._drain_log)

    def _start(self) -> None:
        if self.running:
            return
        selected = [spec for spec in DATA_SPECS if self.vars[spec.key].get()]
        if not selected:
            messagebox.showwarning("没有选择", "至少勾选一个数据项。")
            return
        item_specs = [x for x in selected if x.needs_item]
        item_ids = split_lines(self.item_id.get())
        if item_specs and not item_ids:
            messagebox.showwarning("缺少商品 ID", "你勾选了商品类数据，请填写一个或多个商品 ID。")
            return
        if any(x.needs_keyword for x in selected) and not self.keyword.get().strip():
            messagebox.showwarning("缺少搜索关键词", "你勾选了商品搜索，请填写搜索关键词。")
            return
        try:
            start_value = dt.date.fromisoformat(self.start_date.get().strip())
            end_value = dt.date.fromisoformat(self.end_date.get().strip())
        except ValueError:
            messagebox.showwarning("日期格式错误", "日期必须是 YYYY-MM-DD。")
            return
        if start_value > end_value:
            messagebox.showwarning("日期范围错误", "开始日期不能晚于结束日期。")
            return
        if not TB_CMD.exists():
            messagebox.showerror("项目路径错误", f"找不到：{TB_CMD}")
            return
        mode = self.granularity.get()
        segments = build_segments(start_value, end_value, mode)
        shops = list(dict.fromkeys(split_lines(self.shops.get()))) or [""]
        no_date = {"menu", "excel-tasks", "item-search"}
        estimate = sum(
            (len(item_ids) if spec.needs_item else 1) * (1 if spec.command in no_date else len(segments))
            for spec in selected
        ) * len(shops)
        if estimate > 200:
            if not messagebox.askyesno(
                "请求量较大",
                f"按当前时间维度会发出约 {estimate} 次请求。\n"
                "请求过多容易触发风控或验证码。是否继续？",
            ):
                return
        self.running = True
        self.start_button.configure(state="disabled")
        self.status.set("正在检查取数桥…")
        self._save_settings()
        threading.Thread(target=self._worker_safe, args=(selected, item_ids), daemon=True).start()

    def _scope_args(self, shop: str) -> list[str]:
        args: list[str] = []
        if self.account.get().strip():
            args += ["--account", self.account.get().strip()]
        if shop:
            args += ["--shop", shop]
        if self.browser.get().strip():
            args += ["--browser", self.browser.get().strip()]
        return args

    def _worker_safe(self, selected: list[DataSpec], item_ids: list[str]) -> None:
        try:
            self._worker(selected, item_ids)
        except Exception as exc:
            self._write_log(f"后台导出异常：{type(exc).__name__}: {exc}")
            self.root.after(0, self._finished, False, 1)

    def _worker(self, selected: list[DataSpec], item_ids: list[str]) -> None:
        shops = list(dict.fromkeys(split_lines(self.shops.get()))) or [""]
        output_root = Path(self.output.get().strip()).expanduser()
        output_root.mkdir(parents=True, exist_ok=True)
        start = self.start_date.get().strip()
        end = self.end_date.get().strip()
        scopes = [safe_name(shop or "default-shop") for shop in shops]
        self._write_log("开始 doctor 检查…")
        for shop in shops:
            doctor_args = [str(TB_CMD), *self._scope_args(shop), "doctor"]
            code, out, err = run_process(doctor_args, PROJECT)
            if out.strip():
                self._write_log(out.strip().splitlines()[-1])
            if err.strip():
                self._write_log(err.strip().splitlines()[-1])
            if code != 0:
                self._write_log(f"店铺 {shop or 'default-shop'} doctor 未通过，已停止导出。")
                self.root.after(0, self._finished, False, 1)
                return

        mode = self.granularity.get()
        segments = build_segments(dt.date.fromisoformat(start), dt.date.fromisoformat(end), mode)
        no_date_commands = {"menu", "excel-tasks", "item-search"}

        def segment_count(spec: DataSpec) -> int:
            return 1 if spec.command in no_date_commands else len(segments)

        task_count = sum(
            (len(item_ids) if spec.needs_item else 1) * segment_count(spec) for spec in selected
        )
        total = len(shops) * task_count
        done = 0
        failed = 0
        for shop, scope in zip(shops, scopes):
            scope_dir = output_root / scope
            scope_dir.mkdir(parents=True, exist_ok=True)
            for spec in selected:
                self._write_log(f"[{scope}] {spec.label}")
                for item_id in (item_ids if spec.needs_item else [""]):
                    for label, seg_start, seg_end in (
                        [("", start, end)] if spec.command in no_date_commands else segments
                    ):
                        done += 1
                        suffix = f" {label}" if label else ""
                        self.root.after(0, self.status.set, f"导出 {done}/{total}：{spec.label}{suffix}")
                        args = [str(TB_CMD), *self._scope_args(shop), "sycm", spec.command]
                        file_stem = safe_name(spec.command + (f"-{item_id}" if item_id else "") + (f"-{label}" if label else ""))
                        report_dir = None
                        if spec.command == "item-search":
                            args += [self.keyword.get().strip(), "--raw"]
                        elif spec.command == "item-report":
                            report_dir = scope_dir / f"item-report-{safe_name(item_id)}-{label or end}"
                            report_dir.mkdir(parents=True, exist_ok=True)
                            seg_days = (dt.date.fromisoformat(seg_end) - dt.date.fromisoformat(seg_start)).days + 1
                            report_days = min((7, 15, 30), key=lambda days: abs(days - seg_days))
                            args += ["--item-id", item_id, "--days", str(report_days), "--end", seg_end, "--out", str(report_dir)]
                            file_stem = f"item-report-{safe_name(item_id)}-{label or end}"
                        elif spec.command == "fetch-recent":
                            args += ["--date", seg_end, "--limit", "50"]
                        elif spec.command == "menu":
                            args += ["--all", "--raw"]
                        elif spec.command == "excel-tasks":
                            pass
                        elif spec.command in ITEM_COMMANDS:
                            args += ["--item-id", item_id, "--date", seg_start, "--end-date", seg_end, "--raw"]
                            if spec.command == "item-profile":
                                args += ["--all"]
                        else:
                            if spec.needs_range:
                                args += ["--date", seg_start, "--end-date", seg_end]
                            elif spec.command not in {"preheating-metrics"}:
                                args += ["--date", seg_end]
                            if spec.command != "excel-tasks":
                                args += ["--raw"]
                        if report_dir is not None:
                            result_path = scope_dir / f"item-report-{safe_name(item_id)}-{label or end}-run.log"
                        elif spec.command == "excel-tasks":
                            result_path = scope_dir / f"excel-tasks-{seg_end}.txt"
                        else:
                            result_path = scope_dir / f"{file_stem}.json"
                        code, stdout, stderr = run_process(args, PROJECT)
                        result_path.write_text(stdout + ("\n" + stderr if stderr else ""), encoding="utf-8")
                        if code == 0:
                            self._write_log(f"完成：{result_path}")
                        else:
                            failed += 1
                            self._write_log(f"失败（{code}）：{spec.command}{suffix}，详情：{result_path}")
        self.root.after(0, self._finished, failed == 0, failed)

    def _finished(self, success: bool, failed_count: int = 0) -> None:
        self.running = False
        self.start_button.configure(state="normal")
        if success:
            self.status.set("导出完成")
            messagebox.showinfo("导出完成", f"文件已保存到：\n{self.output.get()}")
        elif failed_count:
            self.status.set(f"完成，但有 {failed_count} 项失败")
            messagebox.showwarning(
                "部分失败",
                f"{failed_count} 项导出失败，其余已保存到：\n{self.output.get()}\n\n详情见运行日志。",
            )
        else:
            self.status.set("已停止")


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print("用法：scripts\\export-selected.cmd [--auto]")
        print("打开 Windows 勾选式导出界面；具体参数在窗口中选择。")
        print("--auto  启动后立刻按上次保存的设置开始导出（不点按钮）")
        return 0
    root = Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except Exception:
        pass
    Exporter(root, headless="--auto" in sys.argv)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
