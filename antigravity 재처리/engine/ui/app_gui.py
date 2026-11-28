# -*- coding: utf-8 -*-
"""Antigravity 스캔 텍스트 재처리 통합 데스크톱 GUI (ui/app_gui.py).

사용자가 폴더를 지정하고 [실행] 버튼을 누르면 지정 폴더 내의 텍스트(.txt) 및 마크다운(.md) 파일에 대해
맞춤법 교정, 띄어쓰기 교정, 스캔 노이즈 제거, 단락/단어 연결, 가독성 줄바꿈을 일괄 수행한다.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

SUITE_ENGINE_DIR = Path(__file__).resolve().parent.parent
SUITE_DIR = SUITE_ENGINE_DIR.parent if SUITE_ENGINE_DIR.name == "engine" else SUITE_ENGINE_DIR
if str(SUITE_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(SUITE_ENGINE_DIR))
if str(SUITE_DIR) not in sys.path:
    sys.path.insert(0, str(SUITE_DIR))

from modules import p06_quality_guard, paths, pipeline_runner

MODE_TITLES = {
    "all": "Antigravity 스캔 텍스트 통합 재처리 프로그램",
    "structure": "[01] 목차·제목 구조화 및 순차 재처리 프로그램",
    "spelling": "[02] 맞춤법 및 OCR 오탈자 교정 프로그램",
    "spacing": "[03] 띄어쓰기 및 문장 경계 교정 프로그램",
    "noise": "[04] 스캔 노이즈 및 깨진 기호 제거 프로그램",
    "paragraph": "[05] 끊어진 단어·단락 연결 및 가독성 줄바꿈 프로그램",
    "quality": "[06] 품질 무결성 검증 및 백업/리포트 프로그램",
}


class ReprocessApp(tk.Tk):
    def __init__(self, initial_mode: str = "all", initial_folder: str | None = None):
        super().__init__()
        self.initial_mode = initial_mode
        self.title(MODE_TITLES.get(initial_mode, MODE_TITLES["all"]))
        self.geometry("920x720")
        self.minsize(820, 640)
        self.configure(bg="#F8F5EE")

        self._msg_queue: queue.Queue = queue.Queue()
        self._worker_thread: threading.Thread | None = None
        self._stop_flag = False
        self._last_report_path: str = ""

        # 상태 변수
        default_dir = initial_folder or str(paths.DEFAULT_TARGET_DIR)
        self.var_folder = tk.StringVar(value=default_dir)
        self.var_file_count = tk.StringVar(value="대상 파일 스캔 중...")
        self.var_include_md = tk.BooleanVar(value=True)
        self.var_include_txt = tk.BooleanVar(value=True)
        self.var_recursive = tk.BooleanVar(value=False)
        self.var_backup = tk.BooleanVar(value=True)

        self.var_p01 = tk.BooleanVar(value=(initial_mode == "structure"))
        self.var_p02 = tk.BooleanVar(value=(initial_mode in ("all", "spelling", "quality")))
        self.var_p03 = tk.BooleanVar(value=(initial_mode in ("all", "spacing", "quality")))
        self.var_p04 = tk.BooleanVar(value=(initial_mode in ("all", "noise", "quality")))
        self.var_p05 = tk.BooleanVar(value=(initial_mode in ("all", "paragraph", "quality")))
        self.var_p06 = tk.BooleanVar(value=True)

        self.var_status = tk.StringVar(value="대기 중 — 폴더를 확인하고 [▶ 재처리 실행] 버튼을 눌러주세요.")

        self._build_ui()
        self._update_file_count()
        self.after(100, self._poll_queue)

    def _build_ui(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("TFrame", background="#F8F5EE")
        style.configure("TLabelframe", background="#F8F5EE", font=("맑은 고딕", 10, "bold"))
        style.configure("TLabelframe.Label", background="#F8F5EE", foreground="#2D241E", font=("맑은 고딕", 10, "bold"))
        style.configure("TLabel", background="#F8F5EE", foreground="#2D241E", font=("맑은 고딕", 10))
        style.configure("TCheckbutton", background="#F8F5EE", foreground="#2D241E", font=("맑은 고딕", 10))
        style.configure("TButton", font=("맑은 고딕", 10))

        # 상단 헤더 배너
        header = tk.Frame(self, bg="#2D241E", padx=18, pady=12)
        header.pack(fill="x")
        tk.Label(
            header,
            text=MODE_TITLES.get(self.initial_mode, MODE_TITLES["all"]),
            bg="#2D241E",
            fg="#F8F5EE",
            font=("맑은 고딕", 14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="맞춤법 교정 · 띄어쓰기 교정 · 스캔 노이즈 제거 · 끊어진 단어/단락 연결 · 가독성 줄바꿈 · 품질 검증",
            bg="#2D241E",
            fg="#D7C9B8",
            font=("맑은 고딕", 9),
        ).pack(anchor="w", pady=(2, 0))

        main = ttk.Frame(self, padding=14)
        main.pack(fill="both", expand=True)

        # 1. 폴더 선택 영역
        frm_folder = ttk.LabelFrame(main, text=" 1. 대상 폴더 지정 (.md / .txt 파일이 들어 있는 폴더) ", padding=10)
        frm_folder.pack(fill="x", pady=(0, 10))

        row1 = ttk.Frame(frm_folder)
        row1.pack(fill="x")
        entry_folder = ttk.Entry(row1, textvariable=self.var_folder, font=("맑은 고딕", 10))
        entry_folder.pack(side="left", fill="x", expand=True, padx=(0, 8))
        entry_folder.bind("<FocusOut>", lambda _e: self._update_file_count())
        entry_folder.bind("<Return>", lambda _e: self._update_file_count())

        tk.Button(
            row1,
            text="📂 폴더 찾아보기...",
            command=self._browse_folder,
            bg="#5C4B3B",
            fg="white",
            font=("맑은 고딕", 9, "bold"),
            relief="flat",
            padx=12,
            pady=4,
            cursor="hand2",
        ).pack(side="left", padx=(0, 6))

        tk.Button(
            row1,
            text="폴더 열기",
            command=self._open_target_folder,
            bg="#E5DEC9",
            fg="#2D241E",
            font=("맑은 고딕", 9),
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="left")

        row2 = ttk.Frame(frm_folder)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(row2, text="마크다운 (.md)", variable=self.var_include_md, command=self._update_file_count).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(row2, text="텍스트 (.txt)", variable=self.var_include_txt, command=self._update_file_count).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(row2, text="하위 폴더 포함", variable=self.var_recursive, command=self._update_file_count).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(row2, text="실행 전 자동 백업 (_백업/)", variable=self.var_backup).pack(side="left")
        ttk.Label(row2, textvariable=self.var_file_count, font=("맑은 고딕", 9, "bold"), foreground="#8C3B2B").pack(side="right")

        # 2. 프로세스(프로그램 종류) 선택 영역
        frm_procs = ttk.LabelFrame(main, text=" 2. 실행할 재처리 프로세스 선택 (종류별 구분) ", padding=10)
        frm_procs.pack(fill="x", pady=(0, 10))

        preset_row = ttk.Frame(frm_procs)
        preset_row.pack(fill="x", pady=(0, 6))
        ttk.Label(preset_row, text="빠른 선택:", font=("맑은 고딕", 9, "bold")).pack(side="left", padx=(0, 8))
        for label, mode_key in [
            ("전체 편집 (권장)", "all"),
            ("02.맞춤법만", "spelling"),
            ("03.띄어쓰기만", "spacing"),
            ("04.노이즈제거만", "noise"),
            ("05.단락/줄바꿈만", "paragraph"),
        ]:
            tk.Button(
                preset_row,
                text=label,
                command=lambda m=mode_key: self._apply_preset(m),
                bg="#E5DEC9",
                fg="#2D241E",
                font=("맑은 고딕", 8),
                relief="flat",
                padx=8,
                pady=2,
                cursor="hand2",
            ).pack(side="left", padx=3)

        ttk.Checkbutton(
            frm_procs,
            text="[01. 구조화 재처리] 02_결과 미처리 원본의 목차·제목 구조화 및 _재처리 생성 (reprocess_book)",
            variable=self.var_p01,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            frm_procs,
            text="[02. 맞춤법·오탈자 교정] 한글 교정기 맞춤법 규칙 + 사용자 사전(user_typos.tsv) + 문맥 기반 OCR 오인식 교정",
            variable=self.var_p02,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            frm_procs,
            text="[03. 띄어쓰기·문장경계 교정] 마침표 누락 복원 + 보조용언·의존명사 띄어쓰기 + Kiwi 형태소 조사 경계 분절",
            variable=self.var_p03,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            frm_procs,
            text="[04. 스캔 노이즈 제거] 짝 깨진 괄호(<…), {…), \"…]) 복원 + 각주 숫자 오인식 제거 + 머리말 앞 중복문단 삭제",
            variable=self.var_p04,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            frm_procs,
            text="[05. 단어·단락 연결 및 줄바꿈] 과분절 어절 병합 + 페이지 경계([p.N])/빈 줄 끊김 연결 + 장문 가독성 단락 분할",
            variable=self.var_p05,
        ).pack(anchor="w", pady=2)
        ttk.Checkbutton(
            frm_procs,
            text="[06. 품질 무결성 게이트] 제목 매칭·순서·글자 보존율 자동 점검 (이탈 시 줄 위치 보존 모드 자동 폴백 및 리포트 저장)",
            variable=self.var_p06,
        ).pack(anchor="w", pady=2)

        # 3. 실행 버튼 및 진행 상태바
        frm_ctrl = ttk.Frame(main)
        frm_ctrl.pack(fill="x", pady=(0, 8))

        self.btn_run = tk.Button(
            frm_ctrl,
            text="▶ 재처리 실행",
            command=self._start_pipeline,
            bg="#B84A39",
            fg="white",
            font=("맑은 고딕", 11, "bold"),
            relief="flat",
            padx=24,
            pady=7,
            cursor="hand2",
        )
        self.btn_run.pack(side="left", padx=(0, 8))

        self.btn_stop = tk.Button(
            frm_ctrl,
            text="⏹ 중지",
            command=self._stop_pipeline,
            bg="#CCCCCC",
            fg="#555555",
            font=("맑은 고딕", 10),
            relief="flat",
            padx=14,
            pady=7,
            state="disabled",
        )
        self.btn_stop.pack(side="left", padx=(0, 8))

        tk.Button(
            frm_ctrl,
            text="⏪ 최근 백업 복원",
            command=self._restore_backup,
            bg="#E5DEC9",
            fg="#2D241E",
            font=("맑은 고딕", 9),
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            frm_ctrl,
            text="📖 매뉴얼 열기",
            command=self._open_manual,
            bg="#5C4B3B",
            fg="white",
            font=("맑은 고딕", 9, "bold"),
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        self.btn_report = tk.Button(
            frm_ctrl,
            text="📊 리포트 열기",
            command=self._open_report,
            bg="#E5DEC9",
            fg="#2D241E",
            font=("맑은 고딕", 9),
            relief="flat",
            padx=12,
            pady=7,
            state="disabled",
        )
        self.btn_report.pack(side="right", padx=(0, 6))

        self.progress = ttk.Progressbar(main, orient="horizontal", mode="determinate")
        self.progress.pack(fill="x", pady=(0, 4))
        ttk.Label(main, textvariable=self.var_status, font=("맑은 고딕", 9, "bold")).pack(anchor="w", pady=(0, 6))

        # 4. 실시간 로그 창
        frm_log = ttk.LabelFrame(main, text=" 실행 로그 및 결과 요약 ", padding=6)
        frm_log.pack(fill="both", expand=True)
        self.txt_log = scrolledtext.ScrolledText(
            frm_log,
            height=12,
            bg="#1E1E1E",
            fg="#E8E6DF",
            insertbackground="white",
            font=("Consolas", 10),
            relief="flat",
        )
        self.txt_log.pack(fill="both", expand=True)

    def _apply_preset(self, mode: str):
        self.var_p01.set(mode == "structure")
        self.var_p02.set(mode in ("all", "spelling"))
        self.var_p03.set(mode in ("all", "spacing"))
        self.var_p04.set(mode in ("all", "noise"))
        self.var_p05.set(mode in ("all", "paragraph"))
        self.var_p06.set(True)

    def _current_options(self) -> pipeline_runner.PipelineOptions:
        return pipeline_runner.PipelineOptions(
            target_dir=Path(self.var_folder.get().strip()),
            include_md=self.var_include_md.get(),
            include_txt=self.var_include_txt.get(),
            recursive=self.var_recursive.get(),
            backup_enabled=self.var_backup.get(),
            run_p01_structure=self.var_p01.get(),
            run_p02_spelling=self.var_p02.get(),
            run_p03_spacing=self.var_p03.get(),
            run_p04_noise=self.var_p04.get(),
            run_p05_paragraph=self.var_p05.get(),
            run_p06_quality=self.var_p06.get(),
        )

    def _update_file_count(self):
        opts = self._current_options()
        files = pipeline_runner.collect_target_files(opts)
        md_cnt = sum(1 for p in files if p.suffix.lower() == ".md")
        txt_cnt = sum(1 for p in files if p.suffix.lower() == ".txt")
        self.var_file_count.set(f"대상 파일: 총 {len(files)}개 (MD {md_cnt}개 · TXT {txt_cnt}개)")

    def _browse_folder(self):
        cur = self.var_folder.get().strip()
        initial = cur if os.path.isdir(cur) else str(paths.PROJECT_ROOT)
        chosen = filedialog.askdirectory(initialdir=initial, title="재처리할 파일(.md / .txt)이 있는 폴더 선택")
        if chosen:
            self.var_folder.set(os.path.normpath(chosen))
            self._update_file_count()

    def _open_target_folder(self):
        folder = self.var_folder.get().strip()
        if os.path.isdir(folder):
            os.startfile(folder)
        else:
            messagebox.showwarning("폴더 확인", f"폴더가 존재하지 않습니다:\n{folder}")

    def _open_manual(self):
        mfile = paths.find_manual_file()
        if mfile is not None:
            os.startfile(str(mfile))
        else:
            messagebox.showinfo("매뉴얼 안내", "매뉴얼 파일을 찾을 수 없습니다.")

    def _open_report(self):
        if self._last_report_path and os.path.isfile(self._last_report_path):
            os.startfile(self._last_report_path)

    def _restore_backup(self):
        target = Path(self.var_folder.get().strip())
        if not target.is_dir():
            messagebox.showwarning("폴더 오류", "유효한 대상 폴더를 먼저 지정해주세요.")
            return
        if not messagebox.askyesno("백업 복원 확인", f"최근 백업본을 아래 폴더로 복원하시겠습니까?\n\n{target}"):
            return
        cnt, bpath = p06_quality_guard.restore_latest_backup(target)
        if cnt > 0:
            self._append_log(f"[복원 완료] {bpath} 에서 파일 {cnt}개를 복원했습니다.")
            messagebox.showinfo("복원 완료", f"최근 백업에서 파일 {cnt}개를 성공적으로 복원했습니다.")
        else:
            messagebox.showinfo("복원 안내", bpath)

    def _append_log(self, msg: str):
        self.txt_log.insert("end", msg + "\n")
        self.txt_log.see("end")

    def _start_pipeline(self):
        opts = self._current_options()
        if not opts.target_dir.is_dir():
            messagebox.showerror("폴더 오류", f"지정한 폴더가 존재하지 않습니다:\n{opts.target_dir}")
            return
        if not any([opts.run_p01_structure, opts.run_p02_spelling, opts.run_p03_spacing, opts.run_p04_noise, opts.run_p05_paragraph]):
            messagebox.showwarning("프로세스 선택", "실행할 재처리 프로세스를 최소 1개 이상 선택해주세요.")
            return

        self._update_file_count()
        self._stop_flag = False
        self.btn_run.configure(state="disabled", bg="#999999")
        self.btn_stop.configure(state="normal", bg="#5C4B3B", fg="white")
        self.progress["value"] = 0
        self.txt_log.delete("1.0", "end")
        self._append_log(f"▶ 재처리 시작 — 대상 폴더: {opts.target_dir}")

        def _worker():
            try:
                res = pipeline_runner.run_pipeline(
                    opts,
                    progress_cb=lambda c, t, fn, m: self._msg_queue.put(("progress", (c, t, fn, m))),
                    stop_check=lambda: self._stop_flag,
                )
                self._msg_queue.put(("done", res))
            except Exception as exc:
                self._msg_queue.put(("error", str(exc)))

        self._worker_thread = threading.Thread(target=_worker, daemon=True)
        self._worker_thread.start()

    def _stop_pipeline(self):
        self._stop_flag = True
        self.var_status.set("중지 요청됨 — 현재 파일 처리 완료 후 중단합니다...")

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._msg_queue.get_nowait()
                if kind == "progress":
                    cur, tot, fname, msg = payload
                    pct = (cur / tot * 100.0) if tot else 100.0
                    self.progress["value"] = pct
                    self.var_status.set(f"진행 중: {cur} / {tot} ({pct:.1f}%) — {fname}")
                    if cur <= 30 or cur % 10 == 0 or cur == tot or "수정 완료" in msg:
                        self._append_log(f"[{cur}/{tot}] {fname} : {msg}")
                elif kind == "done":
                    res = payload
                    self.progress["value"] = 100
                    self.btn_run.configure(state="normal", bg="#B84A39")
                    self.btn_stop.configure(state="disabled", bg="#CCCCCC", fg="#555555")
                    if res.get("report_path"):
                        self._last_report_path = res["report_path"]
                        self.btn_report.configure(state="normal")
                    summary_line = (
                        f"완료! 전체 {res['total_files']}개 중 {res['modified_files']}개 업데이트 "
                        f"(총 {res['total_edits']:,}건 교정, 소요 {res['elapsed_sec']:.1f}초)"
                    )
                    self.var_status.set(summary_line)
                    self._append_log("-" * 72)
                    self._append_log(summary_line)
                    counts = res.get("counts", {})
                    self._append_log(
                        f"  · 맞춤법/오탈자: {counts.get('p02_spelling', 0):,}건 | "
                        f"띄어쓰기/문장경계: {counts.get('p03_spacing', 0):,}건 | "
                        f"스캔노이즈: {counts.get('p04_noise', 0):,}건 | "
                        f"단락연결/줄바꿈: {counts.get('p05_paragraph', 0):,}건"
                    )
                    if res.get("backup_dir"):
                        self._append_log(f"  · 원본 백업 위치: {res['backup_dir']}")
                    if res.get("report_path"):
                        self._append_log(f"  · 결과 리포트: {res['report_path']}")
                elif kind == "error":
                    self.btn_run.configure(state="normal", bg="#B84A39")
                    self.btn_stop.configure(state="disabled", bg="#CCCCCC", fg="#555555")
                    self.var_status.set(f"오류 발생: {payload}")
                    self._append_log(f"[오류] {payload}")
                    messagebox.showerror("실행 오류", payload)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


def main():
    parser = argparse.ArgumentParser(description="Antigravity 스캔 텍스트 재처리 GUI")
    parser.add_argument("--mode", default="all", help="초기 프리셋 모드")
    parser.add_argument("--folder", default=None, help="초기 대상 폴더")
    parser.add_argument("--open-manual", action="store_true", help="HTML 사용매뉴얼 즉시 열기")
    args, _ = parser.parse_known_args()
    if args.open_manual:
        mfile = paths.find_manual_file()
        if mfile is not None:
            os.startfile(str(mfile))
        return

    app = ReprocessApp(initial_mode=args.mode, initial_folder=args.folder)
    app.mainloop()


if __name__ == "__main__":
    main()
