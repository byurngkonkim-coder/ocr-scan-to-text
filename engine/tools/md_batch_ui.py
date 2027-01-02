"""MD 일괄 개선 도구 — 창(START_MD개선.bat). 일은 모두 md_batch.py 가 하고, 이 창은 폴더를 고르고 명령을 돌려 진행을 보여 준다."""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))

BATCH = Path(__file__).resolve().parent / "md_batch.py"


def command(work: str, out: Path, **options) -> list[str]:
    """실행할 명령줄. 콘솔 없는 pythonw 로 창을 띄웠어도 일은 python 으로 돌린다."""
    exe = Path(sys.executable)
    exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    cmd = [str(exe), "-X", "utf8", "-u", str(BATCH), work, "--out", str(out)]
    for k, v in options.items():
        cmd += [f"--{k}", str(v)]
    return cmd


class App:
    def __init__(self, root: tk.Tk):
        import md_batch as mb
        self.mb, self.root, self.proc, self.lines = mb, root, None, queue.Queue()
        root.title("MD 일괄 개선")
        root.geometry("900x620")
        root.minsize(720, 480)
        conf = mb.load_settings()
        if mb.OUT.exists():
            mb.migrate_legacy(mb.OUT)
        self.md, self.pdf = tk.StringVar(value=conf.get("md_dir", "")), tk.StringVar(value=conf.get("pdf_dir", ""))
        self.count, self.target, self.workers = tk.StringVar(value="5"), tk.StringVar(value="모두"), tk.StringVar(value="1")
        box = ttk.Frame(root, padding=12)
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        for r, (label, var) in enumerate((("MD 폴더", self.md), ("PDF 폴더", self.pdf))):
            ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(box, textvariable=var).grid(row=r, column=1, sticky="ew", padx=6)
            ttk.Button(box, text="찾기…", command=lambda v=var, n=label: self.choose(v, n)).grid(row=r, column=2)
        ttk.Label(box, text="PDF 가 MD 와 같은 폴더에 있으면 PDF 폴더를 비워 두세요. 하위 폴더도 함께 봅니다.").grid(
            row=2, column=1, columnspan=2, sticky="w", padx=6)
        bar = ttk.Frame(box)
        bar.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(12, 4))
        self.b_diag = ttk.Button(bar, text="1. 진단", command=self.diagnose)
        self.b_fix = ttk.Button(bar, text="2. 개선", command=self.improve)
        self.b_ai = ttk.Button(bar, text="AI 교정(선택)…", command=self.ai)
        self.b_swap = ttk.Button(bar, text="3. 확인하고 교체…", command=self.replace)
        self.b_stop = ttk.Button(bar, text="멈춤", command=self.stop, state="disabled")
        self.b_work = (self.b_diag, self.b_fix, self.b_ai, self.b_swap)
        for b in (*self.b_work, self.b_stop):
            b.pack(side="left", padx=(0, 8))
        opt = ttk.Frame(box)
        opt.grid(row=4, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Label(opt, text="개선할 책 수(0 = 모두)").pack(side="left")
        ttk.Spinbox(opt, from_=0, to=9999, width=6, textvariable=self.count).pack(side="left", padx=(4, 16))
        ttk.Label(opt, text="대상").pack(side="left")
        ttk.Combobox(opt, values=("모두", "재생성", "재판독"), width=8, state="readonly", textvariable=self.target).pack(
            side="left", padx=(4, 16))
        ttk.Label(opt, text="동시에 할 책").pack(side="left")
        ttk.Spinbox(opt, from_=1, to=4, width=4, textvariable=self.workers).pack(side="left", padx=4)
        view = ttk.Frame(box)
        view.grid(row=5, column=0, columnspan=3, sticky="nsew", pady=(8, 4))
        box.rowconfigure(5, weight=1)
        self.log = tk.Text(view, wrap="word", state="disabled", font=("맑은 고딕", 10))
        scroll = ttk.Scrollbar(view, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        foot = ttk.Frame(box)
        foot.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        for text, pick in (("진단표 열기", lambda: mb.latest_diagnosis(mb.OUT)), ("점검표 열기", lambda: mb.OUT / mb.LOG),
                           ("검토목록 열기", lambda: mb.OUT / mb.REVIEWS),
                           ("결과 폴더 열기", lambda: mb.OUT), ("사용설명 열기", lambda: mb.ROOT / "docs" / "MD일괄개선_사용법.md")):
            ttk.Button(foot, text=text, command=lambda p=pick: self.open(p())).pack(side="left", padx=(0, 8))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = lambda kind, e, tb: messagebox.showerror("오류", f"{kind.__name__}: {e}")
        self.say("폴더를 고르고 '1. 진단'부터 누르세요. 진단은 아무것도 바꾸지 않습니다.")

    # ── 화면 ──
    def say(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def choose(self, var: tk.StringVar, name: str) -> None:
        got = filedialog.askdirectory(title=f"{name} 고르기", initialdir=var.get() or None)
        if got:
            var.set(str(Path(got)))

    def open(self, path: Path | None) -> None:
        if path is None or not path.exists():
            messagebox.showinfo("아직 없음", "아직 만들어지지 않았습니다.")
        else:
            os.startfile(path)

    def folders(self) -> tuple[Path, Path] | None:
        md = Path(self.md.get().strip() or "?")
        pdf = Path(self.pdf.get().strip() or md)
        for name, d in (("MD", md), ("PDF", pdf)):
            if not d.is_dir():
                messagebox.showwarning("폴더 확인", f"{name} 폴더를 찾을 수 없습니다.\n{'' if str(d) == '?' else d}")
                return None
        return md, pdf

    # ── 실행 ──
    def run(self, cmd: list[str], stoppable: bool = False) -> None:
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     encoding="utf-8", errors="replace", env=env, cwd=BATCH.parent.parent,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for b in self.b_work:
            b.configure(state="disabled")
        self.b_stop.configure(state="normal" if stoppable else "disabled")
        threading.Thread(target=self.pump, args=(self.proc,), daemon=True).start()
        self.root.after(200, self.poll)

    def pump(self, proc) -> None:
        for line in proc.stdout:
            self.lines.put(line)
        proc.wait()
        self.lines.put(None)

    def poll(self) -> None:
        while not self.lines.empty():
            line = self.lines.get()
            if line is None:
                self.proc = None
                for b in self.b_work:
                    b.configure(state="normal")
                self.b_stop.configure(state="disabled")
                return
            self.say(line)
        self.root.after(200, self.poll)

    def diagnose(self) -> None:
        if got := self.folders():
            self.say("\n── 진단 ──")
            self.run(command("진단", self.mb.OUT, md=got[0], pdf=got[1]))

    def improve(self) -> None:
        conf = self.mb.load_settings()
        got = self.folders()
        if not got:
            return
        if self.mb.latest_diagnosis(self.mb.OUT) is None or [str(p.resolve()) for p in got] != [conf.get("md_dir"), conf.get("pdf_dir")]:
            messagebox.showinfo("진단 먼저", "이 폴더로 '1. 진단'을 먼저 하세요.")
            return
        n, w = self.count.get().strip(), self.workers.get().strip()
        if not n.isdigit() or not w.isdigit():
            messagebox.showwarning("숫자 확인", "책 수와 동시에 할 책은 숫자로 적으세요.")
            return
        todo = self.mb.pick(self.mb.OUT, int(n), self.target.get())
        if not todo:
            messagebox.showinfo("할 책 없음", "진단표에서 고른 책을 모두 했습니다.")
            return
        mins = sum(float(r["예상 분"] or 0) for r in todo) / max(1, int(w))
        if messagebox.askyesno("개선 시작", f"{len(todo)}권을 나쁜 순서로 고칩니다.\n예상 시간 {self.mb.span(mins)}\n\n"
                                        "원본 폴더는 바꾸지 않고 결과 폴더에만 씁니다. 시작할까요?"):
            self.say("\n── 개선 ──")
            self.run(command("개선", self.mb.OUT, 권수=n, 대상=self.target.get(), 동시=w), stoppable=True)

    def ai(self) -> None:
        todo, born = self.mb.ai_todo(self.mb.OUT), self.mb.ai_page_todo(self.mb.OUT)
        if not todo and not born:
            messagebox.showinfo("할 책 없음", "AI 교정을 할 수 있는데 하지 않은 책이 없습니다.")
            return
        if why := self.mb.ma.ready():
            messagebox.showwarning("Antigravity 확인", why)
            return
        if messagebox.askyesno("AI 교정", "Antigravity 앱에 묻습니다.\n"
                                        f"· 스캔한 책 {len(todo)}권: 판독이 엇갈린 낱말 — 낱말과 앞뒤 서른 자쯤이 구글로 나갑니다.\n"
                                        f"· 글자가 든 책 {len(born)}권: 표가 풀렸거나 줄이 빠진 쪽 — 그 쪽의 글 전체가 구글로 나갑니다.\n"
                                        f"예상 시간 {self.mb.span((len(todo) + len(born)) * self.mb.SEC_AI / 60)}\n\n"
                                        "추가 요금은 없고 구독 사용량을 씁니다. 시작할까요?"):
            self.say("\n── AI 교정 ──")
            self.run(command("AI교정", self.mb.OUT, 권수=0), stoppable=True)

    def stop(self) -> None:
        (self.mb.OUT / self.mb.STOP).write_text("", encoding="utf-8")
        self.b_stop.configure(state="disabled")
        self.say("멈추는 중… 지금 읽는 쪽이나 만드는 책, 이미 보낸 질문까지만 하고 멈춥니다.")

    def replace(self) -> None:
        rows = self.mb.ready(self.mb.OUT)
        if not rows:
            messagebox.showinfo("교체할 책 없음", "판정이 '합격'이고 아직 교체하지 않은 책이 없습니다.")
            return
        ReplaceDialog(self, rows)

    def do_replace(self, names: list[str]) -> None:
        listing = self.mb.OUT / self.mb.WORK_DIR / "_교체할책.txt"
        listing.parent.mkdir(parents=True, exist_ok=True)
        listing.write_text("\n".join(names), encoding="utf-8")
        self.say("\n── 교체 ──")
        self.run(command("교체", self.mb.OUT, 목록=listing))

    def close(self) -> None:
        if self.proc is None:
            self.root.destroy()
        elif str(self.b_stop["state"]) == "normal":
            if messagebox.askyesno("아직 하는 중", "멈추고 닫을까요?\n지금 읽는 쪽까지 저장한 뒤 닫힙니다."):
                self.stop()
                self.wait_close()
        else:
            messagebox.showinfo("아직 하는 중", "진행 중인 일이 끝난 뒤에 닫아 주세요.")

    def wait_close(self) -> None:
        self.root.destroy() if self.proc is None else self.root.after(300, self.wait_close)


class ReplaceDialog:
    COLS = (("MD", 330), ("나쁜 점수", 90), ("정비율", 100), ("제목 수", 90), ("본문 글자", 140), ("방법", 100))

    def __init__(self, app: App, rows: list[dict]):
        self.app, self.top = app, tk.Toplevel(app.root)
        self.top.title("교체할 책 고르기")
        self.top.geometry("900x480")
        self.top.transient(app.root)
        self.top.grab_set()
        ttk.Label(self.top, padding=10, justify="left",
                  text="합격한 책입니다(전 → 후). 두 번 누르면 새 MD 를 열어 볼 수 있습니다. 교체할 책을 고르세요(Ctrl·Shift 로 여러 권).").pack(anchor="w")
        mid = ttk.Frame(self.top)
        mid.pack(fill="both", expand=True, padx=10)
        self.tree = ttk.Treeview(mid, columns=[c for c, _ in self.COLS], show="headings", selectmode="extended")
        for c, w in self.COLS:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, stretch=c == "MD")
        bar = ttk.Scrollbar(mid, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        arrow = lambda r, k, tail="": f"{r[k + ' 전' + tail]} → {r[k + ' 후' + tail]}"
        for i, r in enumerate(rows):
            self.tree.insert("", "end", iid=str(i), values=(r["MD"], arrow(r, "나쁜 점수"), arrow(r, "정비율", "(%)"), arrow(r, "제목"),
                                                            arrow(r, "본문 글자"), r["방법"]))
        self.names = [r["MD"] for r in rows]
        self.tree.bind("<Double-1>", self.show)
        foot = ttk.Frame(self.top, padding=10)
        foot.pack(fill="x")
        ttk.Button(foot, text="모두 고르기", command=lambda: self.tree.selection_set(self.tree.get_children())).pack(side="left")
        ttk.Button(foot, text="취소", command=self.top.destroy).pack(side="right")
        ttk.Button(foot, text="고른 책 교체", command=self.go).pack(side="right", padx=8)

    def show(self, event) -> None:
        if row := self.tree.identify_row(event.y):
            os.startfile(self.app.mb.work_md(self.app.mb.OUT, self.names[int(row)]))

    def go(self) -> None:
        names = [self.names[int(i)] for i in self.tree.selection()]
        if not names:
            messagebox.showinfo("고른 책 없음", "교체할 책을 먼저 고르세요.", parent=self.top)
            return
        if messagebox.askyesno("교체", f"{len(names)}권의 MD 를 새 것으로 바꿉니다.\n옛 MD 는 C: 휴지통에 남고, 교체된 책의 작업 파일(새 MD·판독 json·초안)은 자동 정리됩니다. 바꿀까요?", parent=self.top):
            self.top.destroy()
            self.app.do_replace(names)


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
